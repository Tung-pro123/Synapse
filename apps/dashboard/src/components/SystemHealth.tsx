import { useEffect, useState } from 'react';
import { AlertOctagon, RefreshCw, Search } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { API_BASE_URL, type DeliveryLogItem, type DeliveryStatus, type WSMessage } from '../types';
import type { DateRange } from './DateRangePicker';
import ExportMenu from './ExportMenu';

interface SystemHealthProps {
  lastMessage: WSMessage | null;
  dateRange?: DateRange;
}

export default function SystemHealth({ lastMessage, dateRange }: SystemHealthProps) {
  const [logs, setLogs] = useState<DeliveryLogItem[]>([]);
  const [statusFilter, setStatusFilter] = useState<'all' | DeliveryStatus>('all');
  const [searchText, setSearchText] = useState('');

  const fetchLogs = async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/api/delivery-logs?status=all`);
      if (res.ok) setLogs(await res.json());
    } catch (err) {
      console.error('Failed to fetch delivery logs:', err);
    }
  };

  useEffect(() => {
    fetchLogs();
  }, []);

  useEffect(() => {
    if (!lastMessage || lastMessage.type !== 'new_event' || !lastMessage.data) return;
    const evt = lastMessage.data;
    if (!evt.delivery_status) return;

    const newItem: DeliveryLogItem = {
      message_id: evt.message_id,
      status: evt.delivery_status,
      retry_count: evt.retry_count ?? 0,
      last_error: evt.last_error ?? null,
      updated_at: evt.timestamp || new Date().toISOString(),
      channel: evt.channel,
      raw_text: evt.text || evt.raw_text || '',
    };
    setLogs((prev) => [newItem, ...prev.filter((i) => i.message_id !== newItem.message_id)].slice(0, 100));
  }, [lastMessage]);

  const dlqCount = logs.filter((l) => l.status === 'dlq').length;
  const filteredLogs = logs.filter((l) => {
    if (statusFilter !== 'all' && l.status !== statusFilter) return false;
    if (dateRange && l.updated_at) {
      const d = new Date(l.updated_at);
      const start = new Date(dateRange.from.getFullYear(), dateRange.from.getMonth(), dateRange.from.getDate());
      const end = new Date(dateRange.to.getFullYear(), dateRange.to.getMonth(), dateRange.to.getDate(), 23, 59, 59, 999);
      if (!Number.isNaN(d.getTime()) && (d < start || d > end)) return false;
    }
    if (searchText) {
      const q = searchText.toLowerCase();
      return (
        l.message_id.toLowerCase().includes(q) ||
        l.raw_text.toLowerCase().includes(q) ||
        (l.last_error || '').toLowerCase().includes(q)
      );
    }
    return true;
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex rounded-md border border-border bg-muted/40 p-0.5">
          {(['all', 'dlq', 'retrying', 'sent'] as const).map((st) => (
            <button
              key={st}
              type="button"
              onClick={() => setStatusFilter(st)}
              className={`px-2.5 py-1 rounded text-xs font-medium uppercase transition ${
                statusFilter === st
                  ? 'bg-background text-foreground shadow-sm'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              {st}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2">
          <div className="relative w-48">
            <Search className="absolute left-2.5 top-2 text-muted-foreground" size={14} />
            <Input
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="Lọc ID hoặc lỗi..."
              className="h-8 pl-8 text-xs"
            />
          </div>
          <ExportMenu
            filenamePrefix={`synapse-delivery-${statusFilter}`}
            label="Export"
            getRows={() =>
              filteredLogs.map((l) => ({
                message_id: l.message_id,
                channel: l.channel,
                status: l.status,
                retry_count: l.retry_count,
                last_error: l.last_error || '',
                updated_at: l.updated_at,
                raw_text: l.raw_text,
              }))
            }
          />
          <Button size="sm" variant="outline" onClick={fetchLogs}>
            <RefreshCw size={14} className="mr-1.5" /> Làm mới
          </Button>
        </div>
      </div>

      {dlqCount > 0 && (
        <Alert className="bg-rose-500/10 border-rose-500/30 text-rose-700 dark:text-rose-200">
          <AlertOctagon size={16} className="text-rose-600 dark:text-rose-400" />
          <AlertTitle>Phát hiện {dlqCount} tin nhắn rơi vào Dead Letter Queue</AlertTitle>
          <AlertDescription className="text-xs">
            Hệ thống đã tự động giữ lại toàn bộ tin nhắn lỗi sau 3 lần retry để tránh mất dữ liệu khách hàng.
          </AlertDescription>
        </Alert>
      )}

      <Card className="border-border shadow-sm">
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-semibold">
            Nhật ký gửi tin nhắn ({filteredLogs.length})
          </CardTitle>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Message ID</TableHead>
                <TableHead>Kênh</TableHead>
                <TableHead>Nội dung</TableHead>
                <TableHead>Trạng thái</TableHead>
                <TableHead>Retry</TableHead>
                <TableHead>Lỗi gần nhất</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filteredLogs.slice(0, 50).map((log) => (
                <TableRow
                  key={log.message_id}
                  className={log.status === 'dlq' ? 'bg-rose-500/5' : ''}
                >
                  <TableCell className="font-mono text-xs">{log.message_id}</TableCell>
                  <TableCell className="font-mono text-xs text-muted-foreground">{log.channel}</TableCell>
                  <TableCell className="max-w-xs truncate text-xs">{log.raw_text}</TableCell>
                  <TableCell>
                    {log.status === 'dlq' ? (
                      <Badge className="bg-rose-500/15 text-rose-600 dark:text-rose-300 border border-rose-500/30">
                        <AlertOctagon size={12} className="mr-1" /> DLQ
                      </Badge>
                    ) : log.status === 'retrying' ? (
                      <Badge className="bg-amber-500/15 text-amber-600 dark:text-amber-300 border border-amber-500/30">
                        RETRYING
                      </Badge>
                    ) : (
                      <Badge className="bg-emerald-500/15 text-emerald-600 dark:text-emerald-300 border border-emerald-500/30">
                        SENT
                      </Badge>
                    )}
                  </TableCell>
                  <TableCell className="font-mono text-xs">{log.retry_count} / 3</TableCell>
                  <TableCell className="text-xs text-rose-600 dark:text-rose-400">{log.last_error || '—'}</TableCell>
                </TableRow>
              ))}
              {filteredLogs.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} className="py-8 text-center text-muted-foreground text-xs">
                    Không có log gửi tin nhắn khớp bộ lọc.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}
