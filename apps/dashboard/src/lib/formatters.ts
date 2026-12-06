const TOPIC_LABELS: Record<string, string> = {
  promotion: 'Khuyến mãi',
  refund: 'Hoàn tiền',
  spoiler: 'Tiết lộ nội dung',
  pricing: 'Gói cước & Giá',
  subscription: 'Gói cước & Giá',
  schedule_inquiry: 'Lịch phát sóng',
  schedule_lookup: 'Lịch phát sóng',
  release_schedule: 'Lịch phát sóng',
  episode_availability: 'Tình trạng tập phim',
  episode_info: 'Thông tin tập phim',
  technical_issue: 'Lỗi kỹ thuật',
  subtitle_issue: 'Phụ đề & Âm thanh',
  account_issue: 'Tài khoản & Đăng nhập',
  billing: 'Thanh toán & Gói cước',
  complaint: 'Khiếu nại',
  feedback: 'Góp ý phản hồi',
  knowledge_inquiry: 'Thông tin nền tảng',
  clarification: 'Cần hỏi lại',
  human_support_reply: 'Hỗ trợ trực tiếp',
  spam: 'Tin rác',
  spam_or_noise: 'Tin rác',
  general_inquiry: 'Câu hỏi chung',
  other: 'Chủ đề khác',
  lumaplay_pending_ai: 'Đang chờ xử lý',
};

const ACTION_LABELS: Record<string, string> = {
  reply: 'Tự động trả lời',
  ignore: 'Đã bỏ qua',
  escalate: 'Chờ hỗ trợ',
};

const TABLE_LABELS: Record<string, string> = {
  Knowledge: 'Kho tri thức',
  Schedule_History: 'Lịch phát sóng',
  Episodes: 'Danh mục tập phim',
  Films: 'Danh mục phim',
  QA: 'Hỏi đáp thường gặp',
  Brand_Policy: 'Chính sách thương hiệu',
  Automation_Policy: 'Quy tắc tự động',
  Social_Profiles: 'Hồ sơ mạng xã hội',
};

export function formatViewerName(userId?: string | null): string {
  if (!userId || userId === 'unknown' || userId === 'SOC_DEMO_ANON' || userId === 'SOC_ANON') {
    return 'Khán giả ẩn danh';
  }
  if (userId.toUpperCase().startsWith('SOC')) {
    const code = userId.replace(/^SOC_?/i, '');
    return code ? `Khán giả #${code}` : 'Khán giả ẩn danh';
  }
  if (userId.toLowerCase().includes('admin')) {
    return 'Nhân viên hỗ trợ';
  }
  return userId.replace(/_/g, ' ');
}

export function formatTopic(intent?: string | null): string {
  if (!intent) return 'Câu hỏi chung';
  const key = intent.trim().toLowerCase().replace(/\s+/g, '_');
  if (TOPIC_LABELS[key]) return TOPIC_LABELS[key];
  return intent.replace(/_/g, ' ');
}

export function formatAction(action?: string | null): string {
  if (!action) return 'Đang xử lý';
  return ACTION_LABELS[action] || action;
}

export function formatConversationLabel(convId?: string | null): string {
  if (!convId) return 'Hội thoại';
  if (convId.startsWith('POST')) {
    return `Bài viết #${convId.replace('POST', '')}`;
  }
  const tail = convId.split('_').pop() || convId;
  return `Hội thoại #${tail}`;
}

export function formatDatasetTable(name: string): string {
  return TABLE_LABELS[name] || name.replace(/_/g, ' ');
}

export function formatPlatformName(channel?: string | null): string {
  const ch = (channel || '').toLowerCase();
  if (ch.includes('youtube')) return 'YouTube';
  if (ch.includes('facebook')) return 'Facebook';
  if (ch.includes('tiktok')) return 'TikTok';
  return 'Mạng xã hội';
}

const NAIVE_ISO_RE = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?$/;

export function formatIsoVnTimestamp(ts?: string | null): string {
  if (!ts) return '';
  const raw = ts.trim();
  if (!raw) return '';

  const naiveMatch = raw.match(NAIVE_ISO_RE);
  if (naiveMatch) {
    const [, y, m, d, hh, mm, ss = '00'] = naiveMatch;
    return `${y}-${m}-${d}T${hh}:${mm}:${ss}+07:00`;
  }

  const parsedMs = Date.parse(raw);
  if (Number.isNaN(parsedMs)) {
    return raw;
  }
  const vn = new Date(parsedMs + 7 * 3600 * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return (
    `${vn.getUTCFullYear()}-${pad(vn.getUTCMonth() + 1)}-${pad(vn.getUTCDate())}` +
    `T${pad(vn.getUTCHours())}:${pad(vn.getUTCMinutes())}:${pad(vn.getUTCSeconds())}+07:00`
  );
}

export function formatVnDateTime(ts?: string | null): string {
  const iso = formatIsoVnTimestamp(ts);
  if (!iso) return '';
  const match = iso.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})/);
  if (!match) return iso;
  const [, y, m, d, hh, mm, ss] = match;
  return `${d}/${m}/${y} ${hh}:${mm}:${ss}`;
}
