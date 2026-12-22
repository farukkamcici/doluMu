import { preload } from 'react-dom';
import { setRequestLocale } from 'next-intl/server';
import { HomeScreen } from '@/components/home/HomeScreen';
import { HOME_DATA } from '@/lib/app';

export default async function HomePage({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  setRequestLocale(locale);
  for (const path of HOME_DATA) preload(path, { as: 'fetch', crossOrigin: 'anonymous' });
  return <HomeScreen />;
}
