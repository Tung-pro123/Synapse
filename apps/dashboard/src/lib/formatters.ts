const TOPIC_LABELS: Record<string, string> = {
  order_inquiry: 'Hỏi đơn hàng',
  order_status_inquiry: 'Hỏi tình trạng đơn',
  complaint_refund: 'Khiếu nại hoàn tiền',
  refund_complaint: 'Khiếu nại hoàn trả',
  refund_review: 'Xét duyệt hoàn tiền',
  refund: 'Hoàn tiền',
  complaint: 'Khiếu nại',
  policy_warranty: 'Chính sách bảo hành',
  spam: 'Tin rác',
  tin_rác: 'Tin rác',
  tin_rac: 'Tin rác',
  spam_or_noise: 'Tin nhiễu',
  human_support: 'Cần người hỗ trợ',
  human_support_reply: 'Hỗ trợ trực tiếp',
  schedule: 'Tra cứu lịch',
  schedule_lookup: 'Hỏi lịch chiếu',
  schedule_inquiry: 'Hỏi lịch phát sóng',
  release_schedule: 'Lịch phát sóng',
  technical_issue: 'Lỗi kỹ thuật',
  technical_support: 'Hỗ trợ kỹ thuật',
  subscription: 'Gói đăng ký',
  pricing: 'Giá gói cước',
  pricing_inquiry: 'Hỏi giá gói',
  billing: 'Hóa đơn và gói cước',
  payment: 'Thanh toán',
  promotion: 'Khuyến mãi',
  promo: 'Mã ưu đãi',
  promo_inquiry: 'Hỏi khuyến mãi',
  episode_availability: 'Tình trạng tập phim',
  episode_info: 'Thông tin tập phim',
  subtitle_issue: 'Phụ đề và âm thanh',
  account_issue: 'Tài khoản và đăng nhập',
  feedback: 'Góp ý phản hồi',
  knowledge_inquiry: 'Thông tin nền tảng',
  clarification: 'Cần hỏi lại',
  general: 'Nội dung chung',
  general_inquiry: 'Câu hỏi chung',
  general_question: 'Câu hỏi tổng quát',
  content_request: 'Yêu cầu nội dung',
  spoiler: 'Tiết lộ nội dung',
  legal: 'Vấn đề pháp lý',
  legal_escalation: 'Chuyển xử lý pháp lý',
  security: 'Cảnh báo bảo mật',
  security_escalation: 'Chuyển xử lý bảo mật',
  film_info: 'Hỏi thông tin phim',
  film_information: 'Thông tin phim',
  qa: 'Hỏi đáp thường gặp',
  qa_inquiry: 'Câu hỏi nền tảng',
  out_of_scope_ranking: 'Xếp hạng ngoài phạm vi',
  out_of_scope_inquiry: 'Ngoài phạm vi hỗ trợ',
  other: 'Khác',
  unknown: 'Chưa xác định',
  lumaplay_pending_ai: 'Đang chờ xử lý',
};

const ACTION_LABELS: Record<string, string> = {
  reply: 'Tự động trả lời',
  auto_reply: 'Soạn trả lời tự động',
  ignore: 'Đã bỏ qua',
  escalate: 'Cần người hỗ trợ',
  handoff: 'Bàn giao hỗ trợ',
  clarify: 'Hỏi lại trước khi trả lời',
};

const SENTIMENT_LABELS: Record<string, string> = {
  positive: 'Tích cực',
  neutral: 'Trung tính',
  negative: 'Tiêu cực',
  unknown: 'Chưa rõ',
};

const ACCOUNT_LABELS: Record<string, string> = {
  brand: 'Tài khoản thương hiệu',
  viewer: 'Khán giả',
  unmatched: 'Chưa khớp hồ sơ',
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

function labelKey(value: string): string {
  return value.trim().toLowerCase().replace(/[\s-]+/g, '_');
}

export function formatTopic(intent?: string | null): string {
  if (!intent) return 'Câu hỏi chung';
  const key = labelKey(intent);
  if (TOPIC_LABELS[key]) return TOPIC_LABELS[key];
  return intent.replace(/_/g, ' ');
}

export function formatAction(action?: string | null): string {
  if (!action) return 'Đang xử lý';
  const key = labelKey(action);
  return ACTION_LABELS[key] || action;
}

export function formatSentiment(sentiment?: string | null): string {
  if (!sentiment) return 'Chưa rõ';
  const key = labelKey(sentiment);
  return SENTIMENT_LABELS[key] || sentiment;
}

export function formatAccountLabel(label?: string | null): string {
  if (!label) return 'Chưa khớp hồ sơ';
  const key = labelKey(label);
  return ACCOUNT_LABELS[key] || label;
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
  const ch = (channel || '').trim().toLowerCase();
  if (!ch) return 'Mạng xã hội';
  if (ch.includes('youtube')) return 'YouTube';
  if (ch.includes('facebook')) return 'Facebook';
  if (ch.includes('tiktok')) return 'TikTok';
  return ch.charAt(0).toUpperCase() + ch.slice(1);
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
