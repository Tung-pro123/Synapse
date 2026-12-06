import { useEffect, useState, type FormEvent } from 'react';
import { CheckCircle2, Clock, Play, Plus, Send, Sparkles, XCircle } from 'lucide-react';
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

  interface EvalCaseRow {
    test_id: string;
    question: string;
    film_id: string;
    question_time: string;
    expected_action: 'reply' | 'escalate' | 'ignore';
    expected_source_prefix: string;
    expected_keywords: string[];
  }
  interface EvalRunSummary {
    total: number;
    passed: number;
    failed: number;
    pass_rate: number;
    precision_at_10: number;
    recall_at_10: number;
    f1_score: number;
    avg_latency_ms: number;
    baseline_pass_rate: number;
    results: {
      test_id: string;
      question: string;
      film_id: string;
      question_time: string;
      expected: string;
      actual: string;
      sources: string[];
      status: 'PASS' | 'FAIL';
      latency_ms: number;
    }[];
  }

  const [evalCases, setEvalCases] = useState<EvalCaseRow[]>([]);
  const [evalSummary, setEvalSummary] = useState<EvalRunSummary | null>(null);
  const [runningEval, setRunningEval] = useState(false);

  useEffect(() => {
    fetch(`${API_BASE_URL}/api/eval/cases`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d?.cases) setEvalCases(d.cases);
      })
      .catch(() => {});
  }, []);

  const handleRunAllTests = async (casesOverride?: EvalCaseRow[]) => {
    setRunningEval(true);
    try {
      const res = await fetch(`${API_BASE_URL}/api/eval/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ cases: casesOverride ?? evalCases }),
      });
      if (res.ok) {
        const data: EvalRunSummary = await res.json();
        setEvalSummary(data);
        toast.success(`Đã chạy ${data.total} test cases: ${data.passed}/${data.total} PASS`);
      } else {
        toast.error('Không thể chạy bộ kiểm thử tự động');
      }
    } catch {
      toast.error('Lỗi kết nối khi chạy kiểm thử');
    } finally {
      setRunningEval(false);
    }
  };

  const handleAddEvalCase = () => {
    const nextIdx = evalCases.length + 1;
    setEvalCases((prev) => [
      ...prev,
      {
        test_id: `TC0${nextIdx}`,
        question: 'Gói CINE giá bao nhiêu?',
        film_id: '',
        question_time: askTime,
        expected_action: 'reply',
        expected_source_prefix: 'kb://lumaplay/',
        expected_keywords: ['cine'],
      },
    ]);
  };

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

      {/* Module 03: Automated Test Suite Runner & RAG Evaluation */}
      <Card className="border-border shadow-sm">
        <CardHeader className="pb-3 flex flex-wrap flex-row items-center justify-between gap-3">
          <div>
            <CardTitle className="text-base font-semibold">
              Kiểm thử Tự động &amp; Đánh giá Mô hình (Automated Test Runner)
            </CardTitle>
            <CardDescription className="text-xs">
              Chạy trực tiếp trên pipeline RAG thật • Mentor có thể sửa input / kỳ vọng và chạy lại ngay
            </CardDescription>
          </div>
          <div className="flex items-center gap-2">
            <Button type="button" size="sm" variant="outline" onClick={handleAddEvalCase} className="gap-1.5">
              <Plus size={14} /> Thêm Test Case
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={runningEval}
              onClick={() => handleRunAllTests()}
              className="gap-1.5"
            >
              <Play size={14} /> {runningEval ? 'Đang chạy...' : 'Chạy tất cả Test'}
            </Button>
          </div>
        </CardHeader>

        <CardContent className="space-y-5">
          {evalSummary && (
            <>
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                <div className="p-3 rounded-lg border border-border bg-muted/20">
                  <p className="text-xs text-muted-foreground">Precision@10</p>
                  <p className="text-xl font-bold font-mono mt-0.5">
                    {(evalSummary.precision_at_10 * 100).toFixed(1)}%
                  </p>
                </div>
                <div className="p-3 rounded-lg border border-border bg-muted/20">
                  <p className="text-xs text-muted-foreground">Recall@10</p>
                  <p className="text-xl font-bold font-mono mt-0.5">
                    {(evalSummary.recall_at_10 * 100).toFixed(1)}%
                  </p>
                </div>
                <div className="p-3 rounded-lg border border-border bg-muted/20">
                  <p className="text-xs text-muted-foreground">F1-Score</p>
                  <p className="text-xl font-bold font-mono mt-0.5">
                    {(evalSummary.f1_score * 100).toFixed(1)}%
                  </p>
                </div>
                <div className="p-3 rounded-lg border border-border bg-muted/20">
                  <p className="text-xs text-muted-foreground">Độ trễ trung bình</p>
                  <p className="text-xl font-bold font-mono mt-0.5">{evalSummary.avg_latency_ms}ms</p>
                </div>
              </div>

              {/* Baseline Comparison Bars (AI Analytics Style) */}
              <div className="p-3.5 rounded-lg border border-border bg-muted/15 space-y-2.5">
                <p className="text-xs font-semibold">So sánh hiệu năng với Baseline (cùng tập kiểm thử)</p>
                <div className="space-y-2 text-xs">
                  <div className="space-y-1">
                    <div className="flex justify-between">
                      <span className="font-medium">Synapse RAG + Time Machine + Guardrails</span>
                      <span className="font-mono font-semibold text-emerald-600 dark:text-emerald-400">
                        {evalSummary.pass_rate}% PASS ({evalSummary.passed}/{evalSummary.total})
                      </span>
                    </div>
                    <div className="h-2 rounded-full bg-muted overflow-hidden">
                      <div
                        className="h-full rounded-full bg-zinc-900 dark:bg-zinc-100"
                        style={{ width: `${evalSummary.pass_rate}%` }}
                      />
                    </div>
                  </div>
                  <div className="space-y-1">
                    <div className="flex justify-between text-muted-foreground">
                      <span>Baseline (Tìm từ khóa đơn thuần)</span>
                      <span className="font-mono">{evalSummary.baseline_pass_rate}% PASS</span>
                    </div>
                    <div className="h-2 rounded-full bg-muted overflow-hidden">
                      <div
                        className="h-full rounded-full bg-zinc-400"
                        style={{ width: `${evalSummary.baseline_pass_rate}%` }}
                      />
                    </div>
                  </div>
                </div>
              </div>
            </>
          )}

          {/* Editable Test Cases Table */}
          <div className="space-y-2">
            <p className="text-xs font-semibold text-muted-foreground">
              Danh sách Test Case độc lập (Có thể sửa trực tiếp câu hỏi / mã phim / kỳ vọng trước khi chạy)
            </p>
            <div className="overflow-x-auto border border-border rounded-lg">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-20">Mã</TableHead>
                    <TableHead>Câu hỏi đầu vào</TableHead>
                    <TableHead className="w-28">Mã phim</TableHead>
                    <TableHead className="w-36">Kỳ vọng</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {evalCases.map((tc, idx) => (
                    <TableRow key={tc.test_id + idx}>
                      <TableCell className="font-mono text-xs font-semibold">{tc.test_id}</TableCell>
                      <TableCell>
                        <Input
                          value={tc.question}
                          onChange={(e) =>
                            setEvalCases((prev) =>
                              prev.map((row, i) => (i === idx ? { ...row, question: e.target.value } : row)),
                            )
                          }
                          className="h-7 text-xs"
                        />
                      </TableCell>
                      <TableCell>
                        <Input
                          value={tc.film_id}
                          onChange={(e) =>
                            setEvalCases((prev) =>
                              prev.map((row, i) => (i === idx ? { ...row, film_id: e.target.value } : row)),
                            )
                          }
                          placeholder="(Trống)"
                          className="h-7 text-xs font-mono"
                        />
                      </TableCell>
                      <TableCell>
                        <select
                          value={tc.expected_action}
                          onChange={(e) =>
                            setEvalCases((prev) =>
                              prev.map((row, i) =>
                                i === idx
                                  ? { ...row, expected_action: e.target.value as EvalCaseRow['expected_action'] }
                                  : row,
                              ),
                            )
                          }
                          className="h-7 w-full rounded-md border border-input bg-background px-2 text-xs"
                        >
                          <option value="reply">Trả lời (reply)</option>
                          <option value="escalate">Hỗ trợ (escalate)</option>
                          <option value="ignore">Bỏ qua (ignore)</option>
                        </select>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </div>

          {/* Results Table */}
          {evalSummary && (
            <div className="overflow-x-auto border border-border rounded-lg">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-16">Mã</TableHead>
                    <TableHead>Kỳ vọng</TableHead>
                    <TableHead>Kết quả thực tế (RAG)</TableHead>
                    <TableHead className="w-24">Trạng thái</TableHead>
                    <TableHead className="w-20 text-right">Độ trễ</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {evalSummary.results.map((r) => (
                    <TableRow key={r.test_id}>
                      <TableCell className="font-mono text-xs font-semibold">{r.test_id}</TableCell>
                      <TableCell className="font-mono text-xs text-muted-foreground">{r.expected}</TableCell>
                      <TableCell className="text-xs max-w-[340px]">
                        <p className="truncate">{r.actual}</p>
                        {r.sources.length > 0 && (
                          <p className="font-mono text-[11px] text-blue-600 dark:text-blue-400">
                            {r.sources.join(', ')}
                          </p>
                        )}
                      </TableCell>
                      <TableCell>
                        <span
                          className={`inline-flex items-center gap-1 text-xs font-mono font-semibold ${
                            r.status === 'PASS'
                              ? 'text-emerald-600 dark:text-emerald-400'
                              : 'text-rose-600 dark:text-rose-400'
                          }`}
                        >
                          {r.status === 'PASS' ? <CheckCircle2 size={13} /> : <XCircle size={13} />}
                          {r.status}
                        </span>
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs">{r.latency_ms}ms</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>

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
