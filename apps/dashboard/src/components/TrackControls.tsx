import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { API_BASE_URL } from '../types';

interface TrackStatus {
  url: string;
  status: string;
  detail: string;
  count: number;
  session: { track_code?: string; environment?: string };
  transport?: { mode: string; topic?: string; pending_publish?: number; published?: number; processed?: number };
}

export async function requestTrack<T>(path: string, payload?: Record<string, unknown>): Promise<T> {
  const response = await fetch(`${API_BASE_URL}/api/track/${path}`, {
    method: payload ? 'POST' : 'GET',
    headers: {
      Authorization: `Bearer ${localStorage.getItem('synapse_token') ?? ''}`,
      ...(payload ? { 'Content-Type': 'application/json' } : {}),
    },
    body: payload ? JSON.stringify(payload) : undefined,
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Yêu cầu Track 2 thất bại.');
  return data as T;
}

const LABELS: Record<string, string> = {
  idle: 'Chưa kết nối', connecting: 'Đang kết nối', waiting: 'Đã kết nối, chờ BTC phát',
  receiving: 'Đang nhận dữ liệu', retrying: 'Đang kết nối lại', error: 'Lỗi kết nối', open: 'Chờ xác nhận track',
};

export default function TrackControls() {
  const [status, setStatus] = useState<TrackStatus>();
  const [draft, setDraft] = useState<string>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const result = await requestTrack<TrackStatus>('status');
        if (active) setStatus(result);
      } catch {
        if (active) setStatus(undefined);
      } finally {
        if (active) timer = setTimeout(refresh, 2000);
      }
    }
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, []);

  async function command(action: 'connect' | 'disconnect') {
    setBusy(true);
    setError('');
    try {
      const result = await requestTrack<TrackStatus>(action, action === 'connect' ? { url: (draft ?? status?.url ?? '').trim() } : {});
      setStatus(result);
      if (action === 'connect') setDraft(undefined);
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Không kết nối được.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="lg:col-span-4 border-border shadow-sm">
      <CardHeader>
        <CardTitle className="text-base">Luồng Track 2</CardTitle>
        <CardDescription>{status ? LABELS[status.status] ?? status.status : 'Bộ nhận chưa phản hồi'}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <form className="space-y-2" onSubmit={(event) => { event.preventDefault(); void command('connect'); }}>
          <label htmlFor="track-url" className="text-xs">URL WebSocket của BTC</label>
          <Input id="track-url" type="url" value={draft ?? status?.url ?? ''} onChange={(event) => setDraft(event.target.value)} required className="font-mono text-xs" />
          <div className="flex flex-wrap gap-2">
            <Button type="submit" size="sm" disabled={busy}>Kết nối / đổi URL</Button>
            <Button type="button" size="sm" variant="outline" disabled={busy || !status || status.status === 'idle'} onClick={() => void command('disconnect')}>Ngắt kết nối</Button>
          </div>
        </form>
        {status && <div className="space-y-1 text-xs text-muted-foreground">
          <p>{[status.session.track_code, status.session.environment].filter(Boolean).join(' · ')} · {status.count} bản tin trong phiên</p>
          {status.transport?.mode === 'kafka' && <p>Kafka · {status.transport.topic} · {status.transport.processed} kết quả · {status.transport.pending_publish} chờ gửi</p>}
          {status.detail && <p>{status.detail}</p>}
        </div>}
        {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
      </CardContent>
    </Card>
  );
}
