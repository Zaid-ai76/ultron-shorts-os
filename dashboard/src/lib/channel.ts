export interface ChannelConfig {
  mode: string;
  channel_name: string;
  channel_handle: string;
  channel_id: string;
  niche: string;
  takes_per_short: number;
  auto_publish: boolean;
  default_privacy: string;
  aspect_ratio: string;
  min_duration_sec?: number;
  max_duration_sec: number;
  allow_trading: boolean;
  allow_calls: boolean;
  allow_calendar: boolean;
}

export const DEFAULT_CHANNEL_CONFIG: ChannelConfig = {
  mode: "youtube_shorts_only",
  channel_name: "CLIPS OF STORY",
  channel_handle: "@STORYMASTERZAID",
  channel_id: "UCn2_fCacaM4v8gK5wHChBQQ",
  niche: "storytelling_and_clips",
  takes_per_short: 3,
  auto_publish: false,
  default_privacy: "private",
  aspect_ratio: "1080x1920",
  min_duration_sec: 90,
  max_duration_sec: 180,
  allow_trading: false,
  allow_calls: false,
  allow_calendar: false,
};
