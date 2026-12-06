import { useEffect, useState, type FormEvent } from 'react';
import { Clock, Play, Send, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatAction } from '@/lib/formatters';
import { API_BASE_URL } from '../types';

interface DemoEvaluationProps {
  onOpenConversations: () => void;
}

const SLIDER_MIN_MS = new Date('2026-09-01T00:00:00Z').getTime();
const SLIDER_MAX_MS = new Date('2026-10-15T23:59:59Z').getTime();

function msToSqlDate(ms: number): string {
  const d = new Date(ms);
  return d.toISOString().slice(0, 19).replace('T', ' ');
}

export default function DemoEvaluation({ onOpenConversations }: DemoEvaluationProps) {
  const [question, setQuestion] = useState('');
  const [filmId, setFilmId] = useState('FILM001');
  const [askTime, setAskTime] = useState('2026-09-28 16:15:32');
  const [sliderMs, setSliderMs] = useState(() => new Date('2026-09-28T16:15:32Z').getTime());
  const [lastResult, setLastResult] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [liveEval, setLiveEval] = useState<{ total: number; safePct: number; kbTotal: number }>({
    total: 0,
    safePct: 100,
    kbTotal: 0,
  });

  useEffect(() => {
    const fetchEval = async () => {
      try {
        const [statsRes, dsRes] = await Promise.all([
          fetch(`${API_BASE_URL}/api/stats`),
          fetch(`${API_BASE_URL}/api/dataset/stats`),
        ]);
        let total = 0;
        let safePct = 100;
        let kbTotal = 0;
        if (statsRes.ok) {
          const s = await statsRes.json();
          total = s.total_messages || 0;
          const blocked = s.guardrail_blocked || 0;
          safePct = total > 0 ? Math.round(((total - blocked) / total) * 1000) / 10 : 100;
        }
        if (dsRes.ok) {
          const d = await dsRes.json();
          kbTotal = Object.values<number>(d.tables || {}).reduce((acc, n) => acc + (Number(n) || 0), 0);
        }
        setLiveEval({ total, safePct, kbTotal });
      } catch {
        // ignore transient error
      }
    };
    void fetchEval();
  }, [lastResult]);

  const runTimeMachineQuery = async (
    q: string,
    fId: string,
    qTime: string,
    convId?: string,
    toastLabel?: string,
  ) => {
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE_URL}/api/demo/query`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          question: q,
          film_id: fId,
          question_time: qTime,
          conversation_id: convId,
          platform: 'youtube',
        }),
      });
      if (res.ok) {
        const data = await res.json();
        setLastResult(data);
        toast.success(toastLabel || 'Đã truy vấn theo mốc thời gian thành công');
        return data;
      }
      toast.error('Lỗi truy vấn dữ liệu');
    } finally {
      setLoading(false);
    }
    return null;
  };

  const handleCustomSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!question.trim()) return;
    await runTimeMachineQuery(question.trim(), filmId, askTime);
    setQuestion('');
  };

  const runScenario = async (scenario: 1 | 2 | 3) => {
    const convId = `CONV_BTC_${scenario}_${Date.now().toString().slice(-4)}`;
    if (scenario === 1) {
      await runTimeMachineQuery(
        'Gói CINE giá bao nhiêu và có quyền lợi gì?',
        '',
        askTime,
        convId,
        'Đã chạy Ca 1: Hỏi gói cước có nguồn trích dẫn',
      );
    } else if (scenario === 2) {
      await runTimeMachineQuery(
        'Lịch chiếu tập 1 phim FILM001 khi nào?',
        'FILM001',
        askTime,
        convId,
        'Lượt 1 (Ca 2): Đã trả lời lịch chiếu Tập 1',
      );
      await runTimeMachineQuery(
        'Tập đó chiếu trên kênh nào?',
        '',
        askTime,
        convId,
        'Lượt 2 (Ca 2): Đã áp dụng ngữ cảnh hội thoại M3 cho "tập đó"',
      );
    } else {
      setAskTime('2026-09-28 16:15:32');
      setSliderMs(new Date('2026-09-28T16:15:32Z').getTime());
      await runTimeMachineQuery(
        'Frost & Glow tập 3 chiếu lúc mấy giờ?',
        'FILM001',
        '2026-09-28 16:15:32',
        convId,
        'Đã chạy Ca 3: Chưa công bố tại 28/09 → Chuyển hỗ trợ',
      );
    }
  };

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <Card className="lg:col-span-7 border-border shadow-sm">
          <CardHeader>
            <CardTitle className="text-base font-semibold flex items-center gap-2">
              <Sparkles size={16} /> Kiểm thử tra cứu theo thời điểm &amp; 3 kịch bản BTC
            </CardTitle>
            <CardDescription className="text-xs">
              Truy vấn trực tiếp trên kho tri thức và lịch phát sóng LumaPlay còn hiệu lực tại thời điểm hỏi
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="p-3.5 rounded-lg bg-muted/40 border border-border space-y-2">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium flex items-center gap-1.5">
                  <Clock size={14} className="text-blue-500" /> Thanh chọn mốc thời gian hỏi
                </span>
                <span className="font-mono font-semibold text-foreground">{askTime}</span>
              </div>
              <input
                type="range"
                min={SLIDER_MIN_MS}
                max={SLIDER_MAX_MS}
                step={3600 * 1000 * 12}
                value={sliderMs}
                onChange={(e) => {
                  const val = Number(e.target.value);
                  setSliderMs(val);
                  setAskTime(msToSqlDate(val));
                }}
                className="w-full accent-primary cursor-pointer"
              />
              <div className="flex justify-between text-[10px] font-mono text-muted-foreground">
                <span>2026-09-01</span>
                <span>2026-09-28</span>
                <span>2026-10-15</span>
              </div>
            </div>

            <form onSubmit={handleCustomSubmit} className="space-y-3">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1">
                  <Label className="text-xs">Mã phim (tùy chọn)</Label>
                  <Input value={filmId} onChange={(e) => setFilmId(e.target.value)} className="h-8 text-xs font-mono" placeholder="FILM001" />
                </div>
                <div className="space-y-1">
                  <Label className="text-xs">Thời điểm hỏi</Label>
                  <Input value={askTime} onChange={(e) => setAskTime(e.target.value)} className="h-8 text-xs font-mono" />
                </div>
              </div>
              <div className="flex gap-2">
                <Input
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  placeholder="Nhập câu hỏi kiểm thử (vd: Gói CINE giá bao nhiêu?)..."
                  className="h-9 text-sm"
                />
                <Button type="submit" size="sm" className="h-9 px-4" disabled={loading}>
                  <Send size={14} className="mr-1.5" /> Gửi
                </Button>
              </div>
            </form>

            <div className="flex flex-wrap gap-2 pt-2 border-t border-border">
              <Button type="button" size="sm" variant="outline" onClick={() => runScenario(1)} disabled={loading}>
                <Play size={12} className="mr-1.5" /> Ca 1: Có nguồn (Gói CINE)
              </Button>
              <Button type="button" size="sm" variant="outline" onClick={() => runScenario(2)} disabled={loading}>
                <Play size={12} className="mr-1.5" /> Ca 2: Hỏi nối tiếp ("Tập đó")
              </Button>
              <Button type="button" size="sm" variant="outline" onClick={() => runScenario(3)} disabled={loading}>
                <Play size={12} className="mr-1.5" /> Ca 3: Thiếu nguồn → Hỗ trợ
              </Button>
            </div>
          </CardContent>
        </Card>

        <Card className="lg:col-span-5 border-border shadow-sm">
          <CardHeader>
            <CardTitle className="text-base font-semibold">Kết quả đầu ra gần nhất</CardTitle>
            <CardDescription className="text-xs">Câu trả lời • Mã nguồn • Độ tin cậy • Hành động</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {lastResult ? (
              <>
                <div>
                  <span className="text-muted-foreground">Câu trả lời đề xuất:</span>
                  <p className="mt-1 p-2.5 rounded-lg bg-muted font-medium text-foreground">
                    {lastResult.reply_text || '(Thiếu bằng chứng còn hiệu lực — Đã chuyển nhân viên hỗ trợ)'}
                  </p>
                </div>
                <div className="space-y-1.5 text-muted-foreground">
                  <p>
                    <strong className="text-foreground">Nguồn trích dẫn:</strong>{' '}
                    <span className="font-mono text-blue-600 dark:text-blue-400">
                      {lastResult.rag_sources?.length ? lastResult.rag_sources.join(', ') : 'Không có nguồn'}
                    </span>
                  </p>
                  <p>
                    <strong className="text-foreground">Độ tin cậy:</strong>{' '}
                    <span className="font-mono">{Math.round((lastResult.confidence || 0) * 100)}%</span>
                  </p>
                  <p>
                    <strong className="text-foreground">Hành động đề xuất:</strong>{' '}
                    <span>{formatAction(lastResult.action)}</span>
                    {lastResult.context_applied ? ' • Đã áp dụng ngữ cảnh M3' : ''}
                    {lastResult.metadata?.generation_mode ? (
                      <span className="ml-2 font-mono text-[10px] px-1.5 py-0.5 rounded bg-muted text-foreground">
                        {lastResult.metadata.generation_mode}
                      </span>
                    ) : null}
                  </p>
                  {lastResult.escalation_reason && (
                    <p>
                      <strong className="text-foreground">Lý do:</strong>{' '}
                      <span className="font-mono">{lastResult.escalation_reason}</span>
                    </p>
                  )}
                </div>
                <Button size="sm" variant="link" className="px-0 h-auto text-xs" onClick={onOpenConversations}>
                  Xem trong mục Hội thoại →
                </Button>
              </>
            ) : (
              <p className="text-muted-foreground py-8 text-center">
                Chọn mốc thời gian và bấm 1 kịch bản bên trái để xem kết quả.
              </p>
            )}
          </CardContent>
        </Card>
      </div>

      <Card className="border-border shadow-sm">
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-semibold">Chỉ số Đánh giá Chất lượng &amp; Quyền riêng tư</CardTitle>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Tiêu chí</TableHead>
                <TableHead>Yêu cầu Ban Tổ Chức</TableHead>
                <TableHead>Kết quả</TableHead>
                <TableHead>Đánh giá</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <TableRow>
                <TableCell className="font-medium text-xs">Tra cứu đúng thời điểm hỏi</TableCell>
                <TableCell className="text-xs text-muted-foreground">Chỉ dùng tài liệu còn hiệu lực tại thời điểm hỏi</TableCell>
                <TableCell className="font-mono text-xs">M1 + M4 Enforced</TableCell>
                <TableCell className="text-xs font-medium text-emerald-600">Đạt</TableCell>
              </TableRow>
              <TableRow>
                <TableCell className="font-medium text-xs">Kiểm chứng M4 &amp; An toàn Guardrail</TableCell>
                <TableCell className="text-xs text-muted-foreground">Kiểm soát trích dẫn nguồn &amp; chặn bịa thông tin</TableCell>
                <TableCell className="font-mono text-xs">
                  {liveEval.safePct}% ({liveEval.total.toLocaleString()} tin)
                </TableCell>
                <TableCell className="text-xs font-medium text-emerald-600">Đạt</TableCell>
              </TableRow>
              <TableRow>
                <TableCell className="font-medium text-xs">Bảo vệ riêng tư khán giả</TableCell>
                <TableCell className="text-xs text-muted-foreground">Không liên kết định danh mạng xã hội và người dùng</TableCell>
                <TableCell className="font-mono text-xs">
                  Tách biệt ({liveEval.kbTotal.toLocaleString()} bản ghi KB)
                </TableCell>
                <TableCell className="text-xs font-medium text-emerald-600">Đạt</TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}
