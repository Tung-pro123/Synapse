import { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, Edit3, Search, XCircle } from 'lucide-react';
import { toast } from 'sonner';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardFooter, CardHeader } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { API_BASE_URL, type EscalationTicket, type WSMessage } from '../types';
import type { DateRange } from './DateRangePicker';
import ExportMenu from './ExportMenu';

interface EscalationQueueProps {
  lastMessage: WSMessage | null;
  dateRange?: DateRange;
  reviewerName: string;
}

export default function EscalationQueue({ lastMessage, dateRange, reviewerName }: EscalationQueueProps) {
  const [tickets, setTickets] = useState<EscalationTicket[]>([]);
  const [statusFilter, setStatusFilter] = useState<'pending' | 'approved' | 'dismissed' | 'all'>('pending');
  const [searchText, setSearchText] = useState('');
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draftReply, setDraftReply] = useState<string>('');

  const loadTickets = async (status = statusFilter) => {
    try {
      const res = await fetch(`${API_BASE_URL}/api/escalations?status=${status}`);
      if (res.ok) setTickets(await res.json());
    } catch (err) {
      console.error('Failed to fetch escalations:', err);
    }
  };

  useEffect(() => {
    loadTickets(statusFilter);
  }, [statusFilter]);

  useEffect(() => {
    if (!lastMessage) return;

    if (lastMessage.type === 'new_event' && lastMessage.data?.action === 'escalate') {
      loadTickets(statusFilter);
    } else if (lastMessage.type === 'escalation_resolved' && lastMessage.data?.id) {
      if (statusFilter === 'pending') {
        setTickets((prev) => prev.filter((t) => t.id !== lastMessage.data.id));
      } else {
        loadTickets(statusFilter);
      }
    }
  }, [lastMessage, statusFilter]);

  const handleResolve = async (
    ticket: EscalationTicket,
    status: 'approved' | 'edited_sent' | 'dismissed',
    humanReply?: string,
  ) => {
    try {
      const res = await fetch(`${API_BASE_URL}/api/escalations/${ticket.id}/resolve`, {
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
            ? `Đã bỏ qua ca #${ticket.id}`
            : `Đã duyệt & gửi phản hồi cho ca #${ticket.id}`,
        );
      } else {
        toast.error('Không thể cập nhật trạng thái ca');
      }
    } catch {
      toast.error('Lỗi kết nối tới Backend');
    }
  };

  const filteredTickets = tickets.filter((t) => {
    if (dateRange && t.created_at) {
      const d = new Date(t.created_at);
      const start = new Date(dateRange.from.getFullYear(), dateRange.from.getMonth(), dateRange.from.getDate());
      const end = new Date(dateRange.to.getFullYear(), dateRange.to.getMonth(), dateRange.to.getDate(), 23, 59, 59, 999);
      if (!Number.isNaN(d.getTime()) && (d < start || d > end)) return false;
    }
    if (searchText) {
      const q = searchText.toLowerCase();
      return (
        t.raw_text.toLowerCase().includes(q) ||
        t.intent.toLowerCase().includes(q) ||
        t.channel.toLowerCase().includes(q)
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
                className={`px-2.5 py-1 rounded text-xs font-medium capitalize transition ${
                  statusFilter === st
                    ? 'bg-background text-foreground shadow-sm'
                    : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                {st}
              </button>
            ))}
          </div>
          <span className="text-xs text-muted-foreground font-mono">
            {filteredTickets.length} tickets
          </span>
        </div>

        <div className="flex items-center gap-2">
          <div className="relative w-52">
            <Search className="absolute left-2.5 top-2 text-muted-foreground" size={14} />
            <Input
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="Lọc nội dung / intent..."
              className="h-8 pl-8 text-xs"
            />
          </div>
          <ExportMenu
            filenamePrefix={`synapse-escalations-${statusFilter}`}
            label="Export"
            getRows={() =>
              filteredTickets.map((t) => ({
                id: t.id,
                message_id: t.message_id,
                channel: t.channel,
                status: t.status,
                intent: t.intent,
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
            Không có ca nào khớp bộ lọc hiện tại.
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
                      <Badge variant="outline" className="font-mono text-xs">
                        {ticket.channel}
                      </Badge>
                      <Badge variant="secondary" className="text-[11px] capitalize">
                        {ticket.status}
                      </Badge>
                    </div>
                    <span className="text-xs font-mono text-amber-600 dark:text-amber-400">
                      {ticket.intent} • {(ticket.confidence * 100).toFixed(0)}%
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
                      <span className="font-semibold">Lý do Escalate:</span> {ticket.reason}
                    </AlertDescription>
                  </Alert>

                  {isEditing ? (
                    <Textarea
                      value={draftReply}
                      onChange={(e) => setDraftReply(e.target.value)}
                      rows={3}
                      className="text-sm"
                      placeholder="Nhập câu trả lời của CSKH..."
                    />
                  ) : (
                    <div className="text-xs text-muted-foreground bg-muted/30 p-2.5 rounded border border-border">
                      <span className="font-semibold text-foreground">AI nháp: </span>
                      {ticket.ai_draft_reply || '(Chưa có câu nháp — cần CSKH soạn trực tiếp)'}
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
                        <Button
                          size="sm"
                          onClick={() => handleResolve(ticket, 'approved')}
                        >
                          <CheckCircle2 size={15} className="mr-1.5" /> Duyệt đề xuất
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            setEditingId(ticket.id);
                            setDraftReply(
                              ticket.ai_draft_reply ||
                                'Dạ em xin lỗi anh/chị vì sự cố này, bộ phận CSKH sẽ liên hệ hỗ trợ ngay ạ.',
                            );
                          }}
                        >
                          <Edit3 size={15} className="mr-1.5" /> Sửa câu trả lời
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
