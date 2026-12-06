export type ActionType = 'reply' | 'ignore' | 'escalate';
export type DeliveryStatus = 'sent' | 'retrying' | 'dlq';
export type AIProvider = 'gemini' | 'openai' | 'deepseek' | 'openrouter' | 'ollama_local';

export interface UserProfile {
  id: number;
  username: string;
  email: string;
  role: string;
  bio?: string;
  links?: string[];
  created_at?: string;
}

export interface AIConfigState {
  provider: AIProvider;
  model_name: string;
  masked_keys: string[];
  key_count: number;
  active_key_index: number;
  active_key_masked: string | null;
  local_endpoint: string;
  updated_at?: string;
}

export interface DashboardStats {
  total_messages: number;
  reply_count: number;
  ignore_count: number;
  escalate_count: number;
  high_confidence_replies?: number;
  previous_total?: number | null;
  total_change_pct?: number | null;
  guardrail_blocked: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  sent_count: number;
  retrying_count: number;
  dlq_count: number;
  pending_escalations: number;
}

export interface AnalyticsOverview {
  total: number;
  by_platform: Record<string, number>;
  by_topic: Record<string, number>;
  by_sentiment: Record<string, number>;
  by_action: Record<string, number>;
  response: {
    reply: number;
    escalate: number;
    ignore: number;
    handoff_rate: number;
    avg_confidence: number;
    confidence_buckets: {
      high: number;
      medium: number;
      low: number;
    };
    avg_latency_ms: number;
  };
  timeline: {
    bucket: string;
    total: number;
    replied: number;
    escalated: number;
  }[];
  timeline_grain?: 'hour' | 'day';
  timeline_label?: string;
  support?: {
    escalations: number;
    pending: number;
  };
  by_film: {
    film_id: string;
    title: string;
    total: number;
  }[];
  by_episode: {
    film_id: string;
    title: string;
    episode: number;
    total: number;
  }[];
}

export interface MessageItem {
  message_id: string;
  conversation_id?: string;
  user_id?: string;
  channel: string;
  raw_text?: string;
  text?: string;
  action: ActionType;
  intent: string;
  sentiment: string;
  confidence: number;
  reply_text: string;
  rag_sources: string[];
  guardrail_passed: boolean;
  latency_ms: number;
  delivery_status?: DeliveryStatus | null;
  retry_count?: number;
  last_error?: string | null;
  escalation_reason?: string | null;
  created_at?: string;
  timestamp?: string;
  received_at?: string;
  track?: {
    archive_row_id?: number;
    event_id?: string;
    film_id?: string | null;
    processed_at?: string;
    context_resolution?: string | null;
    transport?: { mode: string; topic: string; partition: number; offset: number } | null;
  } | null;
  metadata?: {
    film_id?: string | null;
    post_id?: string | null;
    parent_message_id?: string | null;
    priority?: string | null;
    spam?: boolean;
    created_at?: string | null;
    generation_mode?: string | null;
    trace_steps?: string[];
  };
}

export interface TrackStatus {
  url: string;
  status: string;
  detail: string;
  count: number;
  session: { track_code?: string; environment?: string };
  transport?: {
    mode: string;
    topic?: string;
    group?: string;
    pending_publish?: number;
    published?: number;
    processed?: number;
    errors?: { producer?: string; consumer?: string };
  };
}

export interface ConversationThread {
  conversation_id: string;
  user_id?: string;
  channel: string;
  film_id?: string | null;
  user_count?: number;
  message_count?: number;
  reply_count?: number;
  escalate_count?: number;
  ignore_count?: number;
  messages: MessageItem[];
}

export interface EscalationTicket {
  id: number;
  message_id: string;
  reason: string;
  status: 'pending' | 'approved' | 'edited_sent' | 'dismissed';
  human_reply: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
  channel: string;
  user_id: string;
  raw_text: string;
  intent: string;
  sentiment: string;
  confidence: number;
  ai_draft_reply: string;
  rag_sources: string[];
}

export interface DeliveryLogItem {
  id?: number;
  message_id: string;
  status: DeliveryStatus;
  retry_count: number;
  last_error: string | null;
  updated_at: string;
  channel: string;
  raw_text: string;
}

export interface WSMessage {
  type: 'new_event' | 'escalation_resolved' | string;
  data: any;
}

export interface AppPreferences {
  // Appearance
  theme: 'light' | 'dark' | 'system';
  font: 'default' | 'inter' | 'mono';
  displayFont: 'default' | 'mono';
  // Display
  contentWidth: 'full' | 'centered';
  sidebarStyle: 'inset' | 'sidebar' | 'floating';
  collapsedSidebar: 'icons' | 'hidden';
  interfaceSize: 'compact' | 'default' | 'large';
  // Notifications
  notifyAbout: 'all' | 'mentions' | 'nothing';
  mobilePush: boolean;
  communicationEmails: boolean;
  marketingEmails: boolean;
  socialEmails: boolean;
  securityEmails: boolean;
  // Account
  fullName: string;
  dateOfBirth: string;
  language: 'en' | 'vi';
}

export const DEFAULT_PREFERENCES: AppPreferences = {
  theme: 'light',
  font: 'default',
  displayFont: 'mono',
  contentWidth: 'full',
  sidebarStyle: 'sidebar',
  collapsedSidebar: 'icons',
  interfaceSize: 'default',
  notifyAbout: 'mentions',
  mobilePush: true,
  communicationEmails: true,
  marketingEmails: false,
  socialEmails: true,
  securityEmails: true,
  fullName: 'Nhật Nguyễn',
  dateOfBirth: '2003-04-18',
  language: 'vi',
};

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');
export const WS_URL = API_BASE_URL.replace(/^http/, 'ws') + '/ws/dashboard';
