import { apiFetch } from '../lib/api';
import { useEffect, useRef, useState } from 'react';
import { Database, RefreshCw, ShieldCheck } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatDatasetTable } from '@/lib/formatters';
import { API_BASE_URL, type TrackStatus, type WSMessage } from '../types';
import ExportMenu from './ExportMenu';

interface RawEventRow {
  event_id: string;
  run_id: string | null;
  sequence_number: number | null;
  business_event_id: string;
  event_time: string;
  pipeline_stage: string;
  status: string;
  created_at: string;
}

interface ProcessedEventRow {
  business_event_id: string;
  first_event_id: string;
  processed_at: string;
}

interface DuplicateRow {
  event_id: string;
  sequence_number: number | null;
  business_event_id: string;
  pipeline_stage: string;
  created_at: string;
}

const WSS_STATUS_LABELS: Record<string, string> = {
  RECEIVED: 'Đã nhận',
  FORWARDED: 'Đã chuyển xử lý',
  QUEUED: 'Đang chờ xử lý',
  PROCESSED: 'Đã xử lý AI',
  FAILED: 'Lỗi xử lý AI',
  DUPLICATE_IGNORED: 'Đã chặn trùng lặp',
  SKIPPED_STAGE: 'Bỏ qua giai đoạn',
};

interface WssIdempotencyLogsProps {
  inbox?: WSMessage[];
}

export default function WssIdempotencyLogs({ inbox = [] }: WssIdempotencyLogsProps) {
  const [subTab, setSubTab] = useState<'raw' | 'processed' | 'duplicates'>('raw');
  const [rawEvents, setRawEvents] = useState<RawEventRow[]>([]);
  const [processedEvents, setProcessedEvents] = useState<ProcessedEventRow[]>([]);
  const [duplicatesBlocked, setDuplicatesBlocked] = useState<DuplicateRow[]>([]);
  const [datasetStats, setDatasetStats] = useState<Record<string, number>>({});
  const [validationChecks, setValidationChecks] = useState<
    { id: string; label: string; issues: number; status: 'PASS' | 'WARN' | 'FAIL' | 'INFO'; detail: string; samples?: string[] }[]
  >([]);
  const [trackStatus, setTrackStatus] = useState<TrackStatus | null>(null);
  const [reloadingExcel, setReloadingExcel] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const pageOffset = useRef(0);
  const PAGE_SIZE = 100;

  const applyLogPage = (data: {
    raw_events?: RawEventRow[];
    processed_events?: ProcessedEventRow[];
    duplicates_blocked?: DuplicateRow[];
    has_more?: boolean;
  }, append: boolean) => {
    const raw = data.raw_events || [];
    const processed = data.processed_events || [];
    const duplicates = data.duplicates_blocked || [];
    setRawEvents((prev) => (append ? [...prev, ...raw] : raw));
    setProcessedEvents((prev) => (append ? [...prev, ...processed] : processed));
    setDuplicatesBlocked((prev) => (append ? [...prev, ...duplicates] : duplicates));
    setHasMore(Boolean(data.has_more));
  };

  const fetchLogPage = async (offset: number, append: boolean) => {
    const logsRes = await apiFetch(`${API_BASE_URL}/api/wss/logs?limit=${PAGE_SIZE}&offset=${offset}`);
    if (!logsRes.ok) return;
    applyLogPage(await logsRes.json(), append);
    pageOffset.current = offset;
  };

  const fetchAux = async () => {
    try {
      const [dsRes, statusRes, valRes] = await Promise.all([
        apiFetch(`${API_BASE_URL}/api/dataset/stats`),
        apiFetch(`${API_BASE_URL}/api/wss/status`),
        apiFetch(`${API_BASE_URL}/api/dataset/validate`),
      ]);
      if (dsRes.ok) {
        const ds = await dsRes.json();
        setDatasetStats(ds.tables || {});
      }
      if (statusRes.ok) {
        const st = await statusRes.json();
        setTrackStatus(st.track_status || null);
      }
      if (valRes.ok) {
        const val = await valRes.json();
        setValidationChecks(val.checks || []);
      }
    } catch (err) {
      console.error('Failed to load dataset summary:', err);
    }
  };

  const fetchLogs = async () => {
    try {
      await fetchLogPage(0, false);
    } catch (err) {
      console.error('Failed to load WSS idempotency logs:', err);
    }
    void fetchAux();
  };

  const loadMore = async () => {
    setLoadingMore(true);
    try {
      await fetchLogPage(pageOffset.current + PAGE_SIZE, true);
    } catch (err) {
      console.error('Failed to load more WSS logs:', err);
    } finally {
      setLoadingMore(false);
    }
  };

  const handleReloadExcel = async () => {
    setReloadingExcel(true);
    try {
      const res = await apiFetch(`${API_BASE_URL}/api/dataset/reload`, { method: 'POST' });
      if (res.ok) {
        const ds = await res.json();
        setDatasetStats(ds.tables || {});
        toast.success('Đã đồng bộ lại dữ liệu từ 2 file Excel');
      } else {
        toast.error('Không thể đồng bộ lại dữ liệu Excel');
      }
    } catch {
      toast.error('Lỗi kết nối khi đồng bộ Excel');
    } finally {
      setReloadingExcel(false);
    }
  };

  useEffect(() => {
    fetchLogs();
  }, []);

  const seenSocket = useRef(0);

  useEffect(() => {
    if (inbox.length < seenSocket.current) seenSocket.current = 0;
    const fresh = inbox.slice(seenSocket.current);
    seenSocket.current = inbox.length;
    if (fresh.some((message) => message.type === 'new_event' || message.type === 'wss_status')) {
      if (pageOffset.current === 0) {
        void fetchLogPage(0, false).catch((err) => console.error('Failed to refresh WSS logs:', err));
      }
    }
  }, [inbox]);

  return (
    <div className="space-y-4">
      <Card className="border-border shadow-sm">
        <CardHeader className="pb-2 flex flex-wrap flex-row items-center justify-between gap-2">
          <div>
            <CardTitle className="text-sm font-semibold flex items-center gap-2">
              <Database size={15} /> Dữ liệu LumaPlay đã nạp từ Ban Tổ Chức
            </CardTitle>
            <CardDescription className="text-xs">
              Các bảng phục vụ tra cứu theo thời điểm và thông tin mạng xã hội ẩn danh
            </CardDescription>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-xs font-medium text-emerald-600 dark:text-emerald-400 flex items-center gap-1.5">
              <ShieldCheck size={14} /> Bảo vệ riêng tư: Tách biệt tài khoản hệ thống
            </span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={handleReloadExcel}
              disabled={reloadingExcel}
              className="h-8 text-xs gap-1.5"
            >
              <RefreshCw size={13} className={reloadingExcel ? 'animate-spin' : ''} />
              {reloadingExcel ? 'Đang đồng bộ...' : 'Đồng bộ lại Excel'}
            </Button>
          </div>
        </CardHeader>
        {trackStatus?.transport?.mode === 'kafka' && (
          <div className="mx-6 mb-1 px-3 py-2 rounded-lg border border-border bg-muted/30 flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-medium">
              Cầu nối Kafka: <span className="font-mono">{trackStatus.transport.topic}</span> ({trackStatus.status})
            </span>
            <span className="font-mono text-muted-foreground">
              Đã đẩy broker: {trackStatus.transport.published ?? 0} • Đã xử lý: {trackStatus.transport.processed ?? 0} • Chờ gửi: {trackStatus.transport.pending_publish ?? 0}
            </span>
          </div>
        )}
        <CardContent className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-2">
          {Object.entries(datasetStats).map(([name, count]) => (
            <div key={name} className="p-2.5 rounded-lg border border-border bg-muted/20">
              <p className="text-xs text-muted-foreground">{formatDatasetTable(name)}</p>
              <p className="text-base font-semibold font-mono mt-0.5">{count.toLocaleString()} dòng</p>
            </div>
          ))}
        </CardContent>
      </Card>

      {/* Module 03: Data Validation */}
      <Card className="border-border shadow-sm">
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-semibold">
            Kiểm tra tính toàn vẹn dữ liệu (Data Validation)
          </CardTitle>
          <CardDescription className="text-xs">
            Tự động rà soát dữ liệu thiếu, trùng lặp, khoảng hiệu lực và liên kết Phim - Tập - Lịch
          </CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
          {validationChecks.map((chk) => (
            <div
              key={chk.id}
              className="flex items-start justify-between gap-3 p-3 rounded-lg border border-border bg-muted/15"
            >
              <div className="min-w-0">
                <p className="text-xs font-medium text-foreground">{chk.label}</p>
                <p className="text-[11px] text-muted-foreground mt-0.5">{chk.detail}</p>
                {chk.samples && chk.samples.length > 0 && (
                  <p className="text-[10px] font-mono text-muted-foreground mt-1 truncate">
                    Mẫu: {chk.samples.join(', ')}
                  </p>
                )}
              </div>
              <span
                className={`text-xs font-mono font-semibold shrink-0 ${
                  chk.status === 'PASS'
                    ? 'text-emerald-600 dark:text-emerald-400'
                    : chk.status === 'INFO'
                      ? 'text-blue-600 dark:text-blue-400'
                      : chk.status === 'WARN'
                        ? 'text-amber-600 dark:text-amber-400'
                        : 'text-rose-600 dark:text-rose-400'
                }`}
              >
                {chk.status}
              </span>
            </div>
          ))}
        </CardContent>
      </Card>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex rounded-md border border-border bg-muted/40 p-0.5">
          <button
            type="button"
            onClick={() => setSubTab('raw')}
            className={`px-3 py-1 rounded text-xs font-medium transition ${
              subTab === 'raw' ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground'
            }`}
          >
            Bản tin gốc ({rawEvents.length})
          </button>
          <button
            type="button"
            onClick={() => setSubTab('processed')}
            className={`px-3 py-1 rounded text-xs font-medium transition ${
              subTab === 'processed' ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground'
            }`}
          >
            Đã xử lý duy nhất ({processedEvents.length})
          </button>
          <button
            type="button"
            onClick={() => setSubTab('duplicates')}
            className={`px-3 py-1 rounded text-xs font-medium transition ${
              subTab === 'duplicates' ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground'
            }`}
          >
            Đã chặn trùng lặp ({duplicatesBlocked.length})
          </button>
        </div>

        <div className="flex items-center gap-2">
          <ExportMenu
            filenamePrefix={`lumaplay-wss-${subTab}`}
            label="Xuất"
            getRows={() =>
              subTab === 'raw'
                ? rawEvents.map((r) => ({ ...r }))
                : subTab === 'processed'
                  ? processedEvents.map((p) => ({ ...p }))
                  : duplicatesBlocked.map((d) => ({ ...d }))
            }
          />
          <Button size="sm" variant="outline" onClick={fetchLogs}>
            <RefreshCw size={14} className="mr-1.5" /> Làm mới
          </Button>
          {hasMore && (
            <Button size="sm" variant="outline" onClick={loadMore} disabled={loadingMore}>
              {loadingMore ? 'Đang tải...' : 'Tải thêm'}
            </Button>
          )}
        </div>
      </div>

      <Card className="border-border shadow-sm">
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-semibold">
            {subTab === 'raw'
              ? 'Nhật ký bản tin gốc từ WebSocket (bao gồm bản phát lại)'
              : subTab === 'processed'
                ? 'Danh sách sự kiện nghiệp vụ đã xử lý duy nhất 1 lần'
                : 'Danh sách bản tin phát lại đã bị chặn trùng lặp'}
          </CardTitle>
        </CardHeader>
        <CardContent>
          {subTab === 'raw' && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Mã bản tin phát</TableHead>
                  <TableHead>Thứ tự</TableHead>
                  <TableHead>Mã nghiệp vụ</TableHead>
                  <TableHead>Giai đoạn</TableHead>
                  <TableHead>Trạng thái</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rawEvents.map((r) => (
                  <TableRow key={r.event_id}>
                    <TableCell className="font-mono text-xs">{r.event_id}</TableCell>
                    <TableCell className="font-mono text-xs">{r.sequence_number ?? '—'}</TableCell>
                    <TableCell className="font-mono text-xs font-medium">{r.business_event_id}</TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      {r.pipeline_stage === 'ANALYZED_ONLY' ? 'Đã phân tích' : r.pipeline_stage}
                    </TableCell>
                    <TableCell className="text-xs font-medium">
                      {WSS_STATUS_LABELS[r.status] || r.status}
                    </TableCell>
                  </TableRow>
                ))}
                {rawEvents.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={5} className="py-8 text-center text-xs text-muted-foreground">
                      Chưa có bản tin WebSocket nào.
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          )}

          {subTab === 'processed' && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Mã nghiệp vụ</TableHead>
                  <TableHead>Mã bản tin đầu tiên</TableHead>
                  <TableHead>Thời điểm xử lý</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {processedEvents.map((p) => (
                  <TableRow key={p.business_event_id}>
                    <TableCell className="font-mono text-xs font-medium">{p.business_event_id}</TableCell>
                    <TableCell className="font-mono text-xs text-muted-foreground">{p.first_event_id}</TableCell>
                    <TableCell className="font-mono text-xs">{p.processed_at}</TableCell>
                  </TableRow>
                ))}
                {processedEvents.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={3} className="py-8 text-center text-xs text-muted-foreground">
                      Chưa có sự kiện nào được xử lý.
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          )}

          {subTab === 'duplicates' && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Mã bản tin trùng</TableHead>
                  <TableHead>Thứ tự</TableHead>
                  <TableHead>Mã nghiệp vụ</TableHead>
                  <TableHead>Thời điểm chặn</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {duplicatesBlocked.map((d) => (
                  <TableRow key={d.event_id} className="bg-amber-500/5">
                    <TableCell className="font-mono text-xs">{d.event_id}</TableCell>
                    <TableCell className="font-mono text-xs">{d.sequence_number ?? '—'}</TableCell>
                    <TableCell className="font-mono text-xs font-medium text-amber-600 dark:text-amber-400">
                      {d.business_event_id}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{d.created_at}</TableCell>
                  </TableRow>
                ))}
                {duplicatesBlocked.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={4} className="py-8 text-center text-xs text-muted-foreground">
                      Chưa có bản tin trùng lặp nào bị chặn.
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
