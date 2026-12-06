import { Globe } from 'lucide-react';

interface PlatformLogoProps {
  channel: string;
  size?: 'sm' | 'md';
}

export default function PlatformLogo({ channel, size = 'md' }: PlatformLogoProps) {
  const ch = channel.toLowerCase();
  const boxClass = size === 'sm' ? 'w-6 h-6' : 'w-9 h-9';
  const iconSize = size === 'sm' ? 13 : 18;

  if (ch.includes('youtube')) {
    return (
      <div
        className={`${boxClass} rounded-full bg-[#FF0000]/10 border border-[#FF0000]/25 flex items-center justify-center shrink-0`}
        title="YouTube"
      >
        <svg width={iconSize} height={iconSize} viewBox="0 0 24 24" aria-hidden="true">
          <path
            fill="#FF0000"
            d="M23.5 6.2a3 3 0 0 0-2.1-2.1C19.5 3.5 12 3.5 12 3.5s-7.5 0-9.4.6A3 3 0 0 0 .5 6.2 31.3 31.3 0 0 0 0 12a31.3 31.3 0 0 0 .5 5.8 3 3 0 0 0 2.1 2.1c1.9.6 9.4.6 9.4.6s7.5 0 9.4-.6a3 3 0 0 0 2.1-2.1A31.3 31.3 0 0 0 24 12a31.3 31.3 0 0 0-.5-5.8Z"
          />
          <path fill="#FFFFFF" d="M9.6 15.6V8.4l6.3 3.6-6.3 3.6Z" />
        </svg>
      </div>
    );
  }

  if (ch.includes('facebook')) {
    return (
      <div
        className={`${boxClass} rounded-full bg-[#1877F2]/10 border border-[#1877F2]/25 flex items-center justify-center shrink-0`}
        title="Facebook"
      >
        <svg width={iconSize} height={iconSize} viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="12" cy="12" r="11" fill="#1877F2" />
          <path
            fill="#FFFFFF"
            d="M15.4 15.3l.5-3.3h-3.1V9.8c0-.9.4-1.8 1.9-1.8h1.4V5.2S14.8 5 13.5 5c-2.6 0-4.3 1.6-4.3 4.4V12H6.4v3.3h2.8V23c.6.1 1.2.1 1.8.1s1.2 0 1.8-.1v-7.7h2.6Z"
          />
        </svg>
      </div>
    );
  }

  if (ch.includes('tiktok')) {
    return (
      <div
        className={`${boxClass} rounded-full bg-zinc-900 text-white border border-zinc-700 flex items-center justify-center shrink-0`}
        title="TikTok"
      >
        <svg width={iconSize} height={iconSize} viewBox="0 0 24 24" aria-hidden="true">
          <path
            fill="#25F4EE"
            d="M16.6 5.8A4.8 4.8 0 0 1 13.7 2h-2.9v13.2a2.6 2.6 0 1 1-1.9-2.5V9.7a5.6 5.6 0 1 0 4.8 5.5V8.5a7.7 7.7 0 0 0 4.5 1.4V7a4.8 4.8 0 0 1-1.6-1.2Z"
          />
          <path
            fill="#FE2C55"
            d="M17.4 6.5A4.8 4.8 0 0 1 14.5 2.7h-2.9v13.2a2.6 2.6 0 1 1-1.9-2.5v-3a5.6 5.6 0 1 0 4.8 5.5V9.2a7.7 7.7 0 0 0 4.5 1.4V7.7a4.8 4.8 0 0 1-1.6-1.2Z"
            opacity="0.7"
          />
        </svg>
      </div>
    );
  }

  return (
    <div
      className={`${boxClass} rounded-full bg-zinc-200 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300 flex items-center justify-center shrink-0`}
      title={channel}
    >
      <Globe size={iconSize - 2} />
    </div>
  );
}
