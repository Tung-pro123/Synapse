import { apiFetch } from '../lib/api';
import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, BookPlus, CheckCircle2, Edit3, Search, XCircle } from 'lucide-react';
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

const STATUS_LABELS: Record<string, string> = {
  pending: 'Chờ duyệt',
  approved: 'Đã duyệt',
  edited_sent: 'Đã sửa đề xuất',
  dismissed: 'Đã bỏ qua',
  all: 'Tất cả',
};

export default function EscalationQueue({ inbox, dateRange, reviewerName }: EscalationQueueProps) {
  const [tickets, setTickets] = useState<EscalationTicket[]>([]);
  const [statusFilter, setStatusFilter] = useState<'pending' | 'approved' | 'dismissed' | 'all'>('pending');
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

  const loadTickets = async (status = statusFilter) => {
    try {
      const params = new URLSearchParams({ status });
      if (dateRange) {
        const start = new Date(dateRange.from.getFullYear(), dateRange.from.getMonth(), dateRange.from.getDate());
        const end = new Date(dateRange.to.getFullYear(), dateRange.to.getMonth(), dateRange.to.getDate(), 23, 59, 59, 999);
        params.set('start_date', start.toISOString());
        params.set('end_date', end.toISOString());
      }
      const res = await apiFetch(`${API_BASE_URL}/api/escalations?${params.toString()}`);
      if (res.ok) setTickets(await res.json());
    } catch (err) {
      console.error('Failed to fetch escalations:', err);
    }
  };

  useEffect(() => {
    loadTickets(statusFilter);
  }, [statusFilter, dateRange]);

  const seenSocket = useRef(0);

  useEffect(() => {
    if (inbox.length < seenSocket.current) seenSocket.current = 0;
    const fresh = inbox.slice(seenSocket.current);
    seenSocket.current = inbox.length;
    if (!fresh.length) return;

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
      loadTickets(statusFilter);
      return;
    }
    if (resolvedIds.size > 0) {
      setTickets((prev) => prev.filter((ticket) => !resolvedIds.has(ticket.id)));
    }
  }, [inbox, statusFilter]);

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

  return (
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
  );
}
