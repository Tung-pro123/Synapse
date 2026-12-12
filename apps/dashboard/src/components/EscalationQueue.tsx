import { apiFetch } from '../lib/api';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  BookPlus,
  CheckCircle2,
  Edit3,
  EyeOff,
  Flag,
  Search,
  Trash2,
  XCircle,
} from 'lucide-react';
import { toast } from 'sonner';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardFooter, CardHeader } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { formatPlatformName, formatTopic } from '@/lib/formatters';
import { API_BASE_URL, type EscalationTicket, type WSMessage } from '../types';
import type { DateRange } from './DateRangePicker';
import ExportMenu from './ExportMenu';
import PlatformLogo from './PlatformLogo';

interface EscalationQueueProps {
  inbox: WSMessage[];
  dateRange?: DateRange | null;
  reviewerName: string;
}

interface CommentReportItem {
  message_id: string;
  raw_text: string;
  comment_created_at: string;
  is_spoiler: boolean;
  moderation_status: string;
  film_id: string;
  film_title: string;
  author: string | null;
  report_count: number;
  reasons: string[];
  latest_reported_at: string;
  report_status: string;
  resolution: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
}

const REASON_LABELS: Record<string, string> = {
  spoiler: 'Tiết lộ nội dung',
  spam: 'Spam',
  abuse: 'Quấy rối',
  other: 'Khác',
};

const REPORT_STATUS_LABELS: Record<string, string> = {
  pending: 'Chờ xử lý',
  resolved: 'Đã xử lý',
  dismissed: 'Đã bỏ qua',
  all: 'Tất cả',
};

const STATUS_LABELS: Record<string, string> = {
  pending: 'Chờ duyệt',
  approved: 'Đã duyệt',
  edited_sent: 'Đã sửa đề xuất',
  dismissed: 'Đã bỏ qua',
  all: 'Tất cả',
};

export default function EscalationQueue({ inbox, dateRange, reviewerName }: EscalationQueueProps) {
  const [queueTab, setQueueTab] = useState<'support' | 'moderation'>('support');
  const [tickets, setTickets] = useState<EscalationTicket[]>([]);
  const [statusFilter, setStatusFilter] = useState<'pending' | 'approved' | 'dismissed' | 'all'>('pending');
  const [reports, setReports] = useState<CommentReportItem[]>([]);
  const [reportFilter, setReportFilter] = useState<'pending' | 'resolved' | 'dismissed' | 'all'>('pending');
  const [searchText, setSearchText] = useState('');
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draftReply, setDraftReply] = useState<string>('');
  const [kbEditingId, setKbEditingId] = useState<number | null>(null);
  const [kbTitle, setKbTitle] = useState('');
  const [kbFilmId, setKbFilmId] = useState('');
  const [kbContent, setKbContent] = useState('');
  const [savingKb, setSavingKb] = useState(false);

  const handleSaveKnowledge = async (ticket: EscalationTicket) => {
    if (!kbTitle.trim() || !kbContent.trim()) {
      toast.error('Vui lòng nhập tiêu đề và nội dung tri thức');
      return;
    }
    setSavingKb(true);
    try {
      const res = await apiFetch(`${API_BASE_URL}/api/kb/update`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          topic: ticket.intent || 'knowledge_inquiry',
          title: kbTitle.trim(),
          content: kbContent.trim(),
          film_id: kbFilmId.trim(),
        }),
      });
      if (res.ok) {
        const data = await res.json();
        setKbEditingId(null);
        toast.success(`Đã bổ sung tri thức mới (${data.source_uri}) vào hệ thống`);
      } else {
        toast.error('Không thể cập nhật kho tri thức');
      }
    } catch {
      toast.error('Lỗi kết nối khi lưu tri thức');
    } finally {
      setSavingKb(false);
    }
  };

  const fetchTicketsList = useCallback(
    async (status: string) => {
      const params = new URLSearchParams({ status });
      if (dateRange) {
        const start = new Date(dateRange.from.getFullYear(), dateRange.from.getMonth(), dateRange.from.getDate());
        const end = new Date(dateRange.to.getFullYear(), dateRange.to.getMonth(), dateRange.to.getDate(), 23, 59, 59, 999);
        params.set('start_date', start.toISOString());
        params.set('end_date', end.toISOString());
      }
      const res = await apiFetch(`${API_BASE_URL}/api/escalations?${params.toString()}`);
      if (res.ok) return res.json();
      return null;
    },
    [dateRange],
  );

  const loadTickets = useCallback(
    async (status = statusFilter) => {
      try {
        const rows = await fetchTicketsList(status);
        if (rows) setTickets(rows);
      } catch (err) {
        console.error('Failed to fetch escalations:', err);
      }
    },
    [fetchTicketsList, statusFilter],
  );

  const loadReports = useCallback(
    async (status = reportFilter) => {
      try {
        const res = await apiFetch(`${API_BASE_URL}/api/moderation/reports?status=${status}`);
        if (res.ok) {
          const data = await res.json();
          setReports(data.items || []);
        }
      } catch (err) {
        console.error('Failed to fetch moderation reports:', err);
      }
    },
    [reportFilter],
  );

  useEffect(() => {
    let active = true;
    fetchTicketsList(statusFilter)
      .then((rows) => {
        if (active && rows) setTickets(rows);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [fetchTicketsList, statusFilter]);

  useEffect(() => {
    let active = true;
    apiFetch(`${API_BASE_URL}/api/moderation/reports?status=${reportFilter}`)
      .then(async (res) => {
        if (!res.ok || !active) return;
        const data = await res.json();
        if (active) setReports(data.items || []);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [reportFilter]);

  const seenSocket = useRef(0);

  useEffect(() => {
    if (inbox.length < seenSocket.current) seenSocket.current = 0;
    const fresh = inbox.slice(seenSocket.current);
    seenSocket.current = inbox.length;
    if (!fresh.length) return;
    if (fresh.some((ev) => ev.type === 'moderation_updated')) {
      apiFetch(`${API_BASE_URL}/api/moderation/reports?status=${reportFilter}`)
        .then(async (res) => {
          if (!res.ok) return;
          const data = await res.json();
          setReports(data.items || []);
        })
        .catch(() => {});
    }

    let needsReload = false;
    const resolvedIds = new Set<number>();
    for (const message of fresh) {
      if (message.type === 'new_event' && message.data?.action === 'escalate') {
        needsReload = true;
      } else if (message.type === 'escalation_resolved' && message.data?.id) {
        resolvedIds.add(message.data.id as number);
      }
    }
    if (needsReload || (resolvedIds.size > 0 && statusFilter !== 'pending')) {
      fetchTicketsList(statusFilter)
        .then((rows) => {
          if (rows) setTickets(rows);
        })
        .catch(() => {});
      return;
    }
    if (resolvedIds.size > 0) {
      queueMicrotask(() => {
        setTickets((prev) => prev.filter((ticket) => !resolvedIds.has(ticket.id)));
      });
    }
  }, [fetchTicketsList, inbox, reportFilter, statusFilter]);

  const handleResolve = async (
    ticket: EscalationTicket,
    status: 'approved' | 'edited_sent' | 'dismissed',
    humanReply?: string,
  ) => {
    try {
      const res = await apiFetch(`${API_BASE_URL}/api/escalations/${ticket.id}/resolve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          status,
          human_reply: humanReply ?? ticket.ai_draft_reply,
          reviewed_by: reviewerName,
        }),
      });

      if (res.ok) {
        if (statusFilter === 'pending') {
          setTickets((prev) => prev.filter((t) => t.id !== ticket.id));
        } else {
          loadTickets(statusFilter);
        }
        setEditingId(null);
        toast.success(
          status === 'dismissed'
            ? `Đã bỏ qua yêu cầu #${ticket.id}`
            : `Đã duyệt và gửi phản hồi cho yêu cầu #${ticket.id}`,
        );
      } else {
        toast.error('Không thể cập nhật trạng thái');
      }
    } catch {
      toast.error('Lỗi kết nối tới máy chủ');
    }
  };

  const handleResolveReport = async (
    item: CommentReportItem,
    action: 'mark_spoiler' | 'remove' | 'dismiss',
  ) => {
    try {
      const res = await apiFetch(
        `${API_BASE_URL}/api/moderation/reports/${encodeURIComponent(item.message_id)}/resolve`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            action,
            reason: item.reasons.join(', ') || action,
          }),
        },
      );
      if (res.ok) {
        await loadReports(reportFilter);
        toast.success(
          action === 'mark_spoiler'
            ? 'Đã che bình luận theo cảnh báo Spoiler'
            : action === 'remove'
              ? 'Đã gỡ bình luận và loại khỏi thống kê công khai'
              : 'Đã bỏ qua báo cáo',
        );
      } else {
        toast.error('Không thể xử lý báo cáo');
      }
    } catch {
      toast.error('Lỗi kết nối tới máy chủ');
    }
  };

  const filteredTickets = tickets.filter((t) => {
    if (searchText) {
      const q = searchText.toLowerCase();
      return (
        t.raw_text.toLowerCase().includes(q) ||
        formatTopic(t.intent).toLowerCase().includes(q) ||
        formatPlatformName(t.channel).toLowerCase().includes(q)
      );
    }
    return true;
  });

  const filteredReports = reports.filter((r) => {
    if (!searchText) return true;
    const q = searchText.toLowerCase();
    return (
      r.raw_text.toLowerCase().includes(q) ||
      (r.author || '').toLowerCase().includes(q) ||
      (r.film_title || r.film_id).toLowerCase().includes(q)
    );
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-3">
        <div className="flex rounded-lg border border-border bg-muted/40 p-1">
          <button
            type="button"
            onClick={() => setQueueTab('support')}
            className={`px-3 py-1.5 rounded-md text-xs font-semibold transition ${
              queueTab === 'support'
                ? 'bg-background text-foreground shadow-sm'
                : 'text-muted-foreground hover:text-foreground'
            }`}
          >
            Hàng đợi CSKH ({tickets.length})
          </button>
          <button
            type="button"
            onClick={() => setQueueTab('moderation')}
            className={`px-3 py-1.5 rounded-md text-xs font-semibold transition flex items-center gap-1.5 ${
              queueTab === 'moderation'
                ? 'bg-background text-foreground shadow-sm'
                : 'text-muted-foreground hover:text-foreground'
            }`}
          >
            <Flag size={13} />
            Báo cáo cộng đồng ({reports.length})
          </button>
        </div>
      </div>

      {queueTab === 'moderation' ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="flex rounded-md border border-border bg-muted/40 p-0.5">
                {(['pending', 'resolved', 'dismissed', 'all'] as const).map((st) => (
                  <button
                    key={st}
                    type="button"
                    onClick={() => setReportFilter(st)}
                    className={`px-2.5 py-1 rounded text-xs font-medium transition ${
                      reportFilter === st
                        ? 'bg-background text-foreground shadow-sm'
                        : 'text-muted-foreground hover:text-foreground'
                    }`}
                  >
                    {REPORT_STATUS_LABELS[st]}
                  </button>
                ))}
              </div>
              <span className="text-xs text-muted-foreground font-mono">
                {filteredReports.length} bình luận
              </span>
            </div>

            <div className="relative w-56">
              <Search className="absolute left-2.5 top-2 text-muted-foreground" size={14} />
              <Input
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="Tìm bình luận, tác giả, phim..."
                className="h-8 pl-8 text-xs"
              />
            </div>
          </div>

          {filteredReports.length === 0 ? (
            <Card className="border-border shadow-sm">
              <CardContent className="py-12 text-center text-muted-foreground text-sm">
                Không có báo cáo bình luận nào ở trạng thái hiện tại.
              </CardContent>
            </Card>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {filteredReports.map((item) => (
                <Card key={item.message_id} className="border-border shadow-sm flex flex-col justify-between">
                  <CardHeader className="pb-2">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-semibold text-foreground">
                        {item.film_title || item.film_id || 'Phim cộng đồng'} · @{item.author || 'viewer'}
                      </span>
                      <span className="font-mono text-rose-600 dark:text-rose-400">
                        {item.report_count} báo cáo
                      </span>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-2.5 flex-1">
                    <p className="text-sm text-foreground bg-muted/60 p-3 rounded-lg border border-border">
                      “{item.raw_text}”
                    </p>
                    <div className="flex flex-wrap gap-1.5 text-[11px]">
                      {item.reasons.map((r) => (
                        <span
                          key={r}
                          className="rounded border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 font-medium text-amber-800 dark:text-amber-300"
                        >
                          {REASON_LABELS[r] || r}
                        </span>
                      ))}
                      <span className="rounded border border-border bg-muted px-2 py-0.5 font-mono text-muted-foreground">
                        Trạng thái tin: {item.moderation_status}
                      </span>
                    </div>
                  </CardContent>
                  {item.report_status === 'pending' && (
                    <CardFooter className="flex flex-wrap gap-2 pt-3 border-t border-border">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => handleResolveReport(item, 'mark_spoiler')}
                      >
                        <EyeOff size={14} className="mr-1.5 text-amber-600" /> Che Spoiler
                      </Button>
                      <Button
                        size="sm"
                        variant="destructive"
                        onClick={() => handleResolveReport(item, 'remove')}
                      >
                        <Trash2 size={14} className="mr-1.5" /> Gỡ bình luận
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="ml-auto text-muted-foreground"
                        onClick={() => handleResolveReport(item, 'dismiss')}
                      >
                        <XCircle size={14} className="mr-1.5" /> Bỏ qua
                      </Button>
                    </CardFooter>
                  )}
                </Card>
              ))}
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex rounded-md border border-border bg-muted/40 p-0.5">
            {(['pending', 'approved', 'dismissed', 'all'] as const).map((st) => (
              <button
                key={st}
                type="button"
                onClick={() => setStatusFilter(st)}
                className={`px-2.5 py-1 rounded text-xs font-medium transition ${
                  statusFilter === st
                    ? 'bg-background text-foreground shadow-sm'
                    : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                {STATUS_LABELS[st]}
              </button>
            ))}
          </div>
          <span className="text-xs text-muted-foreground font-mono">
            {filteredTickets.length} yêu cầu
          </span>
        </div>

        <div className="flex items-center gap-2">
          <div className="relative w-52">
            <Search className="absolute left-2.5 top-2 text-muted-foreground" size={14} />
            <Input
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="Tìm nội dung, chủ đề..."
              className="h-8 pl-8 text-xs"
            />
          </div>
          <ExportMenu
            filenamePrefix={`lumaplay-ho-tro-${statusFilter}`}
            label="Xuất"
            getRows={() =>
              filteredTickets.map((t) => ({
                id: t.id,
                platform: formatPlatformName(t.channel),
                status: STATUS_LABELS[t.status] || t.status,
                topic: formatTopic(t.intent),
                confidence: t.confidence,
                raw_text: t.raw_text,
                reason: t.reason,
                reviewed_by: t.reviewed_by || '',
              }))
            }
          />
        </div>
      </div>

      {filteredTickets.length === 0 ? (
        <Card className="border-border shadow-sm">
          <CardContent className="py-12 text-center text-muted-foreground text-sm">
            Không có yêu cầu hỗ trợ nào khớp bộ lọc hiện tại.
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {filteredTickets.map((ticket) => {
            const isEditing = editingId === ticket.id;
            return (
              <Card key={ticket.id} className="border-border shadow-sm flex flex-col justify-between">
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <PlatformLogo channel={ticket.channel} size="sm" />
                      <span className="text-xs font-medium">{formatPlatformName(ticket.channel)}</span>
                      <span className="text-xs text-muted-foreground">
                        • {STATUS_LABELS[ticket.status] || ticket.status}
                      </span>
                    </div>
                    <span className="text-xs font-mono text-amber-600 dark:text-amber-400">
                      {formatTopic(ticket.intent)} • {(ticket.confidence * 100).toFixed(0)}%
                    </span>
                  </div>
                </CardHeader>

                <CardContent className="space-y-3 flex-1">
                  <p className="text-foreground text-sm bg-muted/60 p-3 rounded-lg border border-border">
                    "{ticket.raw_text}"
                  </p>

                  <Alert className="bg-amber-500/10 border-amber-500/30 text-amber-800 dark:text-amber-200 py-2">
                    <AlertTriangle size={15} className="text-amber-600 dark:text-amber-400" />
                    <AlertDescription className="text-xs">
                      <span className="font-semibold">Lý do chuyển hỗ trợ:</span> {ticket.reason}
                    </AlertDescription>
                  </Alert>

                  {isEditing ? (
                    <Textarea
                      value={draftReply}
                      onChange={(e) => setDraftReply(e.target.value)}
                      rows={3}
                      className="text-sm"
                      placeholder="Nhập câu trả lời của nhân viên hỗ trợ..."
                    />
                  ) : (
                    <div className="text-xs text-muted-foreground bg-muted/30 p-2.5 rounded border border-border">
                      <span className="font-semibold text-foreground">AI nháp: </span>
                      {ticket.ai_draft_reply || '(Chưa có câu nháp — cần nhân viên soạn trực tiếp)'}
                    </div>
                  )}
                  {kbEditingId === ticket.id && (
                    <div className="space-y-2 p-3 rounded-lg border border-blue-500/30 bg-blue-500/5">
                      <p className="text-xs font-semibold text-blue-700 dark:text-blue-300 flex items-center gap-1.5">
                        <BookPlus size={13} /> Bổ sung vào Kho tri thức (Module 02)
                      </p>
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                        <Input
                          value={kbTitle}
                          onChange={(e) => setKbTitle(e.target.value)}
                          placeholder="Tiêu đề chính sách / phim..."
                          className="h-8 text-xs sm:col-span-2"
                        />
                        <Input
                          value={kbFilmId}
                          onChange={(e) => setKbFilmId(e.target.value)}
                          placeholder="Mã phim (tùy chọn)"
                          className="h-8 text-xs font-mono"
                        />
                      </div>
                      <Textarea
                        value={kbContent}
                        onChange={(e) => setKbContent(e.target.value)}
                        rows={2}
                        className="text-xs"
                        placeholder="Nội dung chính sách chuẩn để AI dùng trả lời cho các câu hỏi sau..."
                      />
                      <div className="flex justify-end gap-2">
                        <Button type="button" size="sm" variant="ghost" onClick={() => setKbEditingId(null)}>
                          Đóng
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          disabled={savingKb}
                          onClick={() => handleSaveKnowledge(ticket)}
                        >
                          {savingKb ? 'Đang lưu...' : 'Lưu vào Knowledge Base'}
                        </Button>
                      </div>
                    </div>
                  )}
                </CardContent>

                {ticket.status === 'pending' && (
                  <CardFooter className="flex flex-wrap gap-2 pt-3 border-t border-border">
                    {isEditing ? (
                      <>
                        <Button
                          size="sm"
                          onClick={() => handleResolve(ticket, 'edited_sent', draftReply)}
                        >
                          <CheckCircle2 size={15} className="mr-1.5" /> Lưu bản chỉnh sửa
                        </Button>
                        <Button size="sm" variant="outline" onClick={() => setEditingId(null)}>
                          Hủy
                        </Button>
                      </>
                    ) : (
                      <>
                        <Button size="sm" onClick={() => handleResolve(ticket, 'approved')}>
                          <CheckCircle2 size={15} className="mr-1.5" /> Duyệt đề xuất
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            setEditingId(ticket.id);
                            setDraftReply(
                              ticket.ai_draft_reply ||
                                'Dạ em xin lỗi anh/chị vì sự bất tiện này, bộ phận CSKH LumaPlay sẽ kiểm tra và phản hồi ngay ạ.',
                            );
                          }}
                        >
                          <Edit3 size={15} className="mr-1.5" /> Sửa câu trả lời
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            setKbEditingId(kbEditingId === ticket.id ? null : ticket.id);
                            setKbTitle(`Bổ sung: ${ticket.raw_text.slice(0, 50)}`);
                            setKbFilmId('');
                            setKbContent(ticket.ai_draft_reply || '');
                          }}
                        >
                          <BookPlus size={15} className="mr-1.5" /> Cập nhật tri thức
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="ml-auto text-muted-foreground"
                          onClick={() => handleResolve(ticket, 'dismissed')}
                        >
                          <XCircle size={15} className="mr-1.5" /> Bỏ qua
                        </Button>
                      </>
                    )}
                  </CardFooter>
                )}
              </Card>
            );
          })}
        </div>
      )}
        </div>
      )}
    </div>
  );
}
