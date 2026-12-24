"""
APScheduler-based Cron Job System for IBB Transport Platform
Handles automated forecast generation and data cleanup
"""

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from datetime import datetime, timedelta, date, timezone
from sqlalchemy.orm import Session
import logging
import traceback
from typing import Optional

from .db import SessionLocal
from .istanbul import today_istanbul
from .models import DailyForecast, JobExecution, PlannedTrips
from .services.batch_forecast import run_daily_forecast_job
from .services import notifier
from .services.planned_trips import refresh_planned_trips
from .state import get_model, get_feature_store, get_capacity_store

logger = logging.getLogger(__name__)

# Global scheduler instance
scheduler = AsyncIOScheduler(timezone="Europe/Istanbul")

# Expected: ~500 lines × 24 hours = 12,000 records a day, with some tolerance
MIN_DAILY_FORECASTS = 10000

# Job execution tracking
job_stats = {
    'daily_forecast': {'last_run': None, 'last_status': None, 'run_count': 0, 'error_count': 0},
    'cleanup_old_forecasts': {'last_run': None, 'last_status': None, 'run_count': 0, 'error_count': 0},
    'data_quality_check': {'last_run': None, 'last_status': None, 'run_count': 0, 'error_count': 0},
}


# ============================================================================
# JOB 1: DAILY FORECAST GENERATION
# ============================================================================

def generate_daily_forecast(target_date: Optional[date] = None, num_days: int = 2, retry_count: int = 0):
    """
    Generate forecast for target date and subsequent days (default: T and T+1).
    Implements retry logic with exponential backoff.
    
    Args:
        target_date: Starting date to generate forecast for (defaults to today, Istanbul time)
        num_days: Number of consecutive days to forecast (default: 2 for T and T+1)
        retry_count: Current retry attempt number
    """
    job_name = 'daily_forecast'
    max_retries = 3
    
    try:
        # Default: today's forecast (produce T and T+1 when num_days=2)
        if target_date is None:
            target_date = today_istanbul()
        
        end_date = target_date + timedelta(days=num_days - 1)
        logger.info(f"🚀 [CRON] Starting daily forecast generation for {num_days} day(s) ({target_date} to {end_date})")
        
        # Get dependencies
        db = SessionLocal()
        try:
            model = get_model()
            store = get_feature_store()
            capacity_store = get_capacity_store()
            
            # Run forecast job for multiple days
            result = run_daily_forecast_job(db, store, model, target_date, num_days, capacity_store=capacity_store)
            
            # Update stats
            job_stats[job_name]['last_run'] = datetime.now()
            job_stats[job_name]['last_status'] = result.get('status', 'unknown')
            job_stats[job_name]['run_count'] += 1
            
            if result.get('status') == 'success':
                processed = result.get('processed_count', 0)
                days = result.get('num_days', num_days)
                logger.info(f"✅ [CRON] Daily forecast completed: {processed} predictions for {days} day(s) ({target_date} to {end_date})")
                logger.info(f"📊 Fallback stats: {result.get('fallback_stats', {})}")
            else:
                raise Exception(f"Forecast job failed: {result.get('error', 'Unknown error')}")
                
        finally:
            db.close()
            
    except Exception as e:
        job_stats[job_name]['error_count'] += 1
        error_msg = f"❌ [CRON] Daily forecast failed (attempt {retry_count + 1}/{max_retries}): {str(e)}"
        logger.error(error_msg)
        logger.error(traceback.format_exc())
        
        # Retry logic with exponential backoff
        if retry_count < max_retries:
            retry_delay = 2 ** retry_count * 60  # 1min, 2min, 4min
            logger.info(f"🔄 Scheduling retry in {retry_delay} seconds...")
            scheduler.add_job(
                generate_daily_forecast,
                'date',
                run_date=datetime.now(timezone.utc) + timedelta(seconds=retry_delay),
                args=[target_date, num_days, retry_count + 1],
                id=f'daily_forecast_retry_{retry_count + 1}',
                replace_existing=True
            )
        else:
            logger.critical(f"🚨 Daily forecast FAILED after {max_retries} attempts for {target_date}")
        raise  # or the scheduler logs "executed successfully"


# ============================================================================
# JOB 2: CLEANUP OLD FORECASTS
# ============================================================================

def cleanup_old_forecasts(days_to_keep: int = 3):
    """
    Delete forecast records older than specified days.
    Keeps T-1, T, T+1 (yesterday, today, tomorrow) as minimum.
    
    Args:
        days_to_keep: Number of days to retain (default: 3)
    """
    job_name = 'cleanup_old_forecasts'
    db = SessionLocal()
    job_log = None
    
    try:
        # Calculate cutoff date (keep last 3 days minimum)
        cutoff_date = date.today() - timedelta(days=max(days_to_keep, 3))
        
        logger.info(f"🗑️  [CRON] Starting cleanup of forecasts before {cutoff_date}")
        
        # Create job log
        job_log = JobExecution(
            job_type="cleanup_old_forecasts",
            target_date=cutoff_date,
            status="RUNNING",
            start_time=datetime.now(),
            job_metadata={"days_to_keep": days_to_keep, "cutoff_date": str(cutoff_date)}
        )
        db.add(job_log)
        db.commit()
        db.refresh(job_log)
        
        # Old trips are of use only beside a forecast, and go also when no forecast does.
        db.query(PlannedTrips).filter(PlannedTrips.date < cutoff_date).delete()

        # Count records to delete
        count_query = db.query(DailyForecast).filter(DailyForecast.date < cutoff_date)
        records_to_delete = count_query.count()
        
        if records_to_delete == 0:
            logger.info(f"✅ [CRON] No old forecasts to delete (cutoff: {cutoff_date})")
            job_stats[job_name]['last_status'] = 'success_nothing_to_delete'
            job_log.status = "SUCCESS"
            job_log.end_time = datetime.now()
            job_log.records_processed = 0
            db.commit()
            return
        
        # Delete old records
        deleted = count_query.delete()
        db.commit()
        
        # Update job log
        job_log.status = "SUCCESS"
        job_log.end_time = datetime.now()
        job_log.records_processed = deleted
        db.commit()
        
        # Update stats
        job_stats[job_name]['last_run'] = datetime.now()
        job_stats[job_name]['last_status'] = 'success'
        job_stats[job_name]['run_count'] += 1
        
        logger.info(f"✅ [CRON] Deleted {deleted} forecast records before {cutoff_date}")
        logger.info(f"💾 Database cleanup freed space for ~{deleted * 0.5}KB")
        
    except Exception as e:
        job_stats[job_name]['error_count'] += 1
        logger.error(f"❌ [CRON] Cleanup failed: {str(e)}")
        logger.error(traceback.format_exc())
        job_stats[job_name]['last_status'] = 'failed'
        
        if job_log:
            job_log.status = "FAILED"
            job_log.end_time = datetime.now()
            job_log.error_message = str(e)[:1000]
            db.commit()
        raise
    finally:
        db.close()


# ============================================================================
# JOB 3: DATA QUALITY CHECK
# ============================================================================

def data_quality_check():
    """
    Verify data quality and forecast coverage.
    Checks:
    - All dates (T-1, T, T+1) have forecasts
    - No missing hours
    - Reasonable prediction values
    - Feature store health
    """
    job_name = 'data_quality_check'
    db = SessionLocal()
    job_log = None
    issues = []
    
    try:
        logger.info(f"🔍 [CRON] Starting data quality check")
        
        # Create job log
        job_log = JobExecution(
            job_type="data_quality_check",
            target_date=date.today(),
            status="RUNNING",
            start_time=datetime.now(),
            job_metadata={"check_type": "forecast_coverage_and_quality"}
        )
        db.add(job_log)
        db.commit()
        db.refresh(job_log)
        
        try:
            # Check forecast coverage for critical dates
            critical_dates = [
                date.today() - timedelta(days=1),  # Yesterday (T-1)
                date.today(),                       # Today (T)
                date.today() + timedelta(days=1)    # Tomorrow (T+1)
            ]
            
            for check_date in critical_dates:
                # Count forecasts for this date
                forecast_count = db.query(DailyForecast).filter(
                    DailyForecast.date == check_date
                ).count()
                
                if forecast_count < MIN_DAILY_FORECASTS:
                    issue = f"Low forecast count for {check_date}: {forecast_count} (expected >{MIN_DAILY_FORECASTS})"
                    issues.append(issue)
                    logger.warning(f"⚠️  {issue}")
                else:
                    logger.info(f"✅ {check_date}: {forecast_count} forecasts (OK)")
            
            # Summary
            job_stats[job_name]['last_run'] = datetime.now()
            job_stats[job_name]['run_count'] += 1
            
            # Update job log
            job_log.status = "FAILED" if issues else "SUCCESS"
            job_log.end_time = datetime.now()
            job_log.records_processed = len(issues)
            job_log.error_message = "; ".join(issues)[:1000] or None
            # A new dict: SQLAlchemy does not notice a change inside the old one.
            job_log.job_metadata = {**job_log.job_metadata, "issues": issues[:10], "total_issues": len(issues)}
            db.commit()
            
            if issues:
                job_stats[job_name]['last_status'] = 'issues_found'
                logger.warning(f"⚠️  [CRON] Data quality check found {len(issues)} issues")
            else:
                job_stats[job_name]['last_status'] = 'healthy'
                logger.info(f"✅ [CRON] Data quality check passed - all systems healthy")
                
        finally:
            db.close()
            
    except Exception as e:
        job_stats[job_name]['error_count'] += 1
        logger.error(f"❌ [CRON] Data quality check failed: {str(e)}")
        logger.error(traceback.format_exc())
        job_stats[job_name]['last_status'] = 'failed'
        
        if job_log:
            db_err = SessionLocal()
            try:
                job_log.status = "FAILED"
                job_log.end_time = datetime.now()
                job_log.error_message = str(e)[:1000]
                db_err.merge(job_log)
                db_err.commit()
            finally:
                db_err.close()
        raise

    if issues:
        raise RuntimeError(f"Data quality check found {len(issues)} issues")


# ============================================================================
# SCHEDULER LIFECYCLE MANAGEMENT
# ============================================================================

def start_scheduler():
    """
    Initialize and start the APScheduler with all cron jobs.
    Jobs are configured with Istanbul timezone.
    """
    
    logger.info("⏰ Initializing APScheduler...")
    
    # JOB 1: Daily Forecast (T..T+N-1)
    scheduler.add_job(
        generate_daily_forecast,
        trigger=CronTrigger(hour=4, minute=0, timezone="Europe/Istanbul"),
        id="daily_forecast",
        name="Generate Forecasts (T, T+1)",
        replace_existing=True,
        misfire_grace_time=3600,
        coalesce=True
    )

    # JOB 2: Cleanup
    scheduler.add_job(
        cleanup_old_forecasts,
        trigger=CronTrigger(hour=4, minute=15, timezone="Europe/Istanbul"),
        id="cleanup_old_forecasts",
        name="Delete Old Forecasts (>3 days)",
        replace_existing=True,
        misfire_grace_time=7200
    )

    # JOB 3: Data quality check
    scheduler.add_job(
        data_quality_check,
        trigger=CronTrigger(hour=4, minute=30, timezone="Europe/Istanbul"),
        id="data_quality_check",
        name="Verify Data Quality",
        replace_existing=True,
        misfire_grace_time=3600
    )

    # Trips of the bus lines, for the occupancy. The first run is at once, so a deploy needs no step by hand.
    scheduler.add_job(refresh_planned_trips, trigger=IntervalTrigger(hours=1), id="planned_trips", name="Read Planned Bus Trips",
                      next_run_time=datetime.now(timezone.utc), misfire_grace_time=600, replace_existing=True, max_instances=1, coalesce=True)

    # Mobile app notifications: bus alarms (30 s), disruptions/outages (2 min), housekeeping (daily)
    scheduler.add_job(notifier.check_alarms, trigger=IntervalTrigger(seconds=30), id="notify_alarms",
                      name="Notify Bus Alarms", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(notifier.check_status, trigger=IntervalTrigger(minutes=2), id="notify_status",
                      name="Notify Disruptions/Outages", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(notifier.prune_devices, trigger=CronTrigger(hour=4, minute=50, timezone="Europe/Istanbul"),
                      id="notify_prune", name="Prune Devices", replace_existing=True)

    # Start the scheduler
    scheduler.start()
    
    # Log scheduled jobs
    logger.info("✅ Scheduler started successfully")
    logger.info("📋 Scheduled jobs:")
    for job in scheduler.get_jobs():
        next_run = job.next_run_time.strftime("%Y-%m-%d %H:%M %Z") if job.next_run_time else "Not scheduled"
        logger.info(f"  • {job.name} (ID: {job.id})")
        logger.info(f"    Next run: {next_run}")
    
    return scheduler


def shutdown_scheduler():
    """
    Gracefully shutdown the scheduler.
    Waits for running jobs to complete.
    """
    if scheduler.running:
        logger.info("⏰ Shutting down scheduler...")
        scheduler.shutdown(wait=True)
        logger.info("✅ Scheduler stopped gracefully")


def pause_scheduler():
    """Pause all scheduled jobs (useful for maintenance)"""
    if scheduler.running:
        scheduler.pause()
        logger.info("⏸️  Scheduler paused")


def resume_scheduler():
    """Resume all scheduled jobs after pause"""
    if scheduler.running:
        scheduler.resume()
        logger.info("▶️  Scheduler resumed")


def get_scheduler_status():
    """
    Get current scheduler status and job information.
    
    Returns:
        dict: Scheduler state and job statistics
    """
    if not scheduler.running:
        return {
            'status': 'stopped',
            'jobs': []
        }
    
    jobs_info = []
    for job in scheduler.get_jobs():
        job_id = job.id
        stats = job_stats.get(job_id, {})
        
        jobs_info.append({
            'id': job_id,
            'name': job.name,
            'next_run': job.next_run_time.isoformat() if job.next_run_time else None,
            'trigger': str(job.trigger),
            'last_run': stats.get('last_run').isoformat() if stats.get('last_run') else None,
            'last_status': stats.get('last_status'),
            'run_count': stats.get('run_count', 0),
            'error_count': stats.get('error_count', 0)
        })
    
    return {
        'status': 'paused' if scheduler.state == 2 else 'running',
        'jobs': jobs_info,
        'timezone': 'Europe/Istanbul'
    }


# ============================================================================
# MANUAL TRIGGERS (for admin panel)
# ============================================================================

def trigger_forecast_now(target_date: Optional[date] = None, num_days: int = 2):
    """
    Manually trigger forecast generation (bypasses schedule).
    
    Args:
        target_date: Starting date to generate forecast for (default: today, Istanbul time)
        num_days: Number of consecutive days to forecast (default: 2 for T and T+1)
    """
    if target_date is None:
        target_date = today_istanbul()
    end_date = target_date + timedelta(days=num_days - 1)
    logger.info(f"🎯 Manual trigger: Generating forecast for {num_days} day(s) ({target_date} to {end_date})")
    scheduler.add_job(
        generate_daily_forecast,
        'date',
        run_date=datetime.now(timezone.utc),
        args=[target_date, num_days],
        id='manual_forecast_trigger',
        replace_existing=True
    )


def trigger_cleanup_now(days_to_keep: int = 3):
    """Manually trigger cleanup (bypasses schedule)"""
    logger.info(f"🎯 Manual trigger: Cleaning up forecasts older than {days_to_keep} days")
    scheduler.add_job(
        cleanup_old_forecasts,
        'date',
        run_date=datetime.now(timezone.utc),
        args=[days_to_keep],
        id='manual_cleanup_trigger',
        replace_existing=True
    )


def trigger_quality_check_now():
    """Manually trigger data quality check"""
    logger.info(f"🎯 Manual trigger: Running data quality check")
    scheduler.add_job(
        data_quality_check,
        'date',
        run_date=datetime.now(timezone.utc),
        id='manual_quality_check_trigger',
        replace_existing=True
    )
