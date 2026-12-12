import { useState, type FormEvent } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  CalendarClock,
  Clapperboard,
  Eye,
  EyeOff,
  Film,
  KeyRound,
  MessageSquareHeart,
  ShieldCheck,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { API_BASE_URL, type UserProfile } from '../types';

interface AuthPageProps {
  initialMode?: 'login' | 'register';
  onAuthenticated: (token: string, user: UserProfile) => void;
  onCancel?: () => void;
  cancelLabel?: string;
}

export default function AuthPage({
  initialMode = 'login',
  onAuthenticated,
  onCancel,
  cancelLabel = 'Về trang chủ',
}: AuthPageProps) {
  const [mode, setMode] = useState<'login' | 'register'>(initialMode);
  const [firstName, setFirstName] = useState('');
  const [lastName, setLastName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [agreeTerms, setAgreeTerms] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [infoModal, setInfoModal] = useState<'terms' | 'privacy' | 'forgot' | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);

    if (mode === 'register') {
      if (password !== confirmPassword) {
        setError('Mật khẩu xác nhận không khớp');
        return;
      }
      if (!agreeTerms) {
        setError('Vui lòng đồng ý với Điều khoản dịch vụ và Chính sách bảo mật');
        return;
      }
    }

    setLoading(true);
    try {
      const endpoint = mode === 'login' ? '/api/auth/login' : '/api/auth/register';
      const payload =
        mode === 'login'
          ? { username: email, password }
          : { first_name: firstName, last_name: lastName, email, password };

      const res = await fetch(`${API_BASE_URL}${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      const data = await res.json();
      if (!res.ok) {
        setError(data.detail || 'Xác thực thất bại');
        return;
      }

      localStorage.setItem('synapse_token', data.token);
      toast.success(
        mode === 'login'
          ? `Chào mừng ${data.user.username} quay lại rạp!`
          : `Chào mừng ${data.user.username} gia nhập SynapseCinema!`,
      );
      onAuthenticated(data.token, data.user);
    } catch {
      setError('Không thể kết nối tới máy chủ');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen w-full grid grid-cols-1 lg:grid-cols-2 bg-[#F8FAFC] text-slate-900 font-sans selection:bg-[#0B0F19] selection:text-[#F59E0B]">
      {/* Left 50%: Full-Bleed Vivid Cinema Theater Experience (Zero Gradients) */}
      <aside className="relative hidden lg:flex flex-col justify-between overflow-hidden bg-[#0B0F19] text-white">
        <img
          src="/cinema/cinema-theater-auth.jpg"
          alt="Khán giả thưởng thức phim tại phòng chiếu ấm cúng của SynapseCinema"
          className="syn-breath absolute inset-0 h-full w-full object-cover object-center"
        />

        {/* Top Floating Header Pills (Solid Translucent Surfaces Only) */}
        <div className="relative z-10 flex items-center justify-between p-7 xl:p-9">
          <div className="inline-flex items-center gap-3 rounded-2xl border border-white/15 bg-[#0B0F19]/90 px-4 py-2.5 backdrop-blur-md shadow-[0_12px_30px_rgba(0,0,0,0.35)]">
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#D97706] text-white">
              <Clapperboard size={16} />
            </span>
            <div className="flex items-center gap-2.5">
              <span className="font-display text-base font-extrabold tracking-tight text-white">
                SynapseCinema
              </span>
              <span className="h-3.5 w-px bg-white/20" />
              <span className="text-xs font-medium text-slate-300">Rạp phim trực tuyến</span>
            </div>
          </div>

          {onCancel && (
            <button
              type="button"
              onClick={onCancel}
              className="inline-flex items-center gap-1.5 rounded-2xl border border-white/15 bg-[#0B0F19]/90 px-4 py-2.5 text-xs font-semibold text-white backdrop-blur-md shadow-[0_12px_30px_rgba(0,0,0,0.35)] hover:border-[#F59E0B] hover:bg-[#111827] hover:text-[#F59E0B] transition-colors"
            >
              <ArrowLeft size={14} />
              {cancelLabel}
            </button>
          )}
        </div>

        {/* Bottom Docked Cinema Invitation Card */}
        <div className="relative z-10 mt-auto p-7 xl:p-9">
          <div className="syn-fade-up max-w-xl rounded-2xl border border-white/15 bg-[#0B0F19]/95 p-6 xl:p-7 backdrop-blur-md shadow-[0_24px_56px_rgba(0,0,0,0.55)]">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-[#D97706] px-3 py-1 text-[11px] font-bold uppercase tracking-wider text-white">
              <Film size={12} /> Không gian điện ảnh mỗi tối
            </span>

            <h2 className="mt-3.5 font-display text-2xl xl:text-[28px] font-extrabold leading-[1.22] tracking-tight text-white">
              Thưởng thức phim hay và trò chuyện cùng những người cùng gu.
            </h2>

            <p className="mt-2.5 text-sm leading-relaxed text-slate-300">
              Từ phim tâm lý sâu lắng, hành động kịch tính đến hoạt hình cuối tuần — theo dõi lịch tập mới và chia sẻ cảm nhận thật thoải mái.
            </p>

            <div className="mt-5 grid grid-cols-3 gap-2.5 border-t border-white/10 pt-4 text-xs">
              <div className="rounded-xl bg-[#141B2D] px-3 py-2.5 border border-white/10">
                <div className="flex items-center gap-1.5 font-bold text-[#FBBF24]">
                  <Film size={13} /> 540+ Tác phẩm
                </div>
                <div className="mt-0.5 text-[11px] text-slate-400">Phim lẻ &amp; nhiều tập</div>
              </div>
              <div className="rounded-xl bg-[#141B2D] px-3 py-2.5 border border-white/10">
                <div className="flex items-center gap-1.5 font-bold text-white">
                  <CalendarClock size={13} className="text-[#FBBF24]" /> Lịch chiếu mới
                </div>
                <div className="mt-0.5 text-[11px] text-slate-400">Nhắc tập theo tuần</div>
              </div>
              <div className="rounded-xl bg-[#141B2D] px-3 py-2.5 border border-white/10">
                <div className="flex items-center gap-1.5 font-bold text-white">
                  <MessageSquareHeart size={13} className="text-emerald-400" /> Cộng đồng sạch
                </div>
                <div className="mt-0.5 text-[11px] text-slate-400">Tránh spoil đoạn kết</div>
              </div>
            </div>
          </div>
        </div>
      </aside>

      {/* Right 50%: Balanced Form Canvas */}
      <main className="flex flex-col justify-between px-5 py-6 sm:px-10 sm:py-8 lg:px-14 xl:px-20">
        {/* Mobile & Tablet Cinema Preview Strip */}
        <div className="lg:hidden space-y-4 pb-5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 font-display font-extrabold text-base text-slate-950">
              <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#0B0F19] text-[#F59E0B]">
                <Clapperboard size={15} />
              </span>
              <span>SynapseCinema</span>
            </div>
            {onCancel && (
              <button
                type="button"
                onClick={onCancel}
                className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:border-slate-900 hover:text-slate-950"
              >
                <ArrowLeft size={13} />
                {cancelLabel}
              </button>
            )}
          </div>
          <div className="relative h-44 w-full overflow-hidden rounded-2xl border border-slate-200 bg-[#0B0F19]">
            <img
              src="/cinema/cinema-theater-auth.jpg"
              alt="Rạp chiếu SynapseCinema"
              className="h-full w-full object-cover object-center"
            />
          </div>
        </div>

        <div className="hidden lg:block h-4" />

        {/* Center Card */}
        <div className="mx-auto my-auto w-full max-w-[460px] py-4">
          <div className="syn-pop-in rounded-2xl border border-[#E2E8F0] bg-white p-7 sm:p-9 shadow-[0_24px_60px_-16px_rgba(15,23,42,0.08)] space-y-6">
            {/* Switcher Tabs */}
            <div className="grid grid-cols-2 rounded-xl border border-slate-200 bg-slate-100 p-1">
              <button
                type="button"
                onClick={() => {
                  setMode('login');
                  setError(null);
                }}
                className={`rounded-lg py-2.5 text-xs font-bold transition-all duration-200 ${
                  mode === 'login'
                    ? 'bg-[#0B0F19] text-white shadow-sm'
                    : 'text-slate-600 hover:text-slate-950'
                }`}
              >
                Đăng nhập
              </button>
              <button
                type="button"
                onClick={() => {
                  setMode('register');
                  setError(null);
                }}
                className={`rounded-lg py-2.5 text-xs font-bold transition-all duration-200 ${
                  mode === 'register'
                    ? 'bg-[#0B0F19] text-white shadow-sm'
                    : 'text-slate-600 hover:text-slate-950'
                }`}
              >
                Tạo tài khoản
              </button>
            </div>

            <div key={mode} className="syn-pop-in space-y-5">
              <div className="space-y-1.5">
                <h1 className="font-display text-2xl sm:text-[26px] font-extrabold tracking-tight text-slate-950">
                  {mode === 'login' ? 'Chào mừng trở lại rạp phim' : 'Tạo tài khoản xem phim'}
                </h1>
                <p className="text-sm leading-relaxed text-slate-500">
                  {mode === 'login'
                    ? 'Đăng nhập bằng email hoặc tên tài khoản để tiếp tục xem phim và bình luận cùng mọi người.'
                    : 'Đăng ký miễn phí trong 30 giây để lưu danh sách phim và theo dõi các tập sắp chiếu.'}
                </p>
              </div>

              {error && (
                <Alert variant="destructive" className="py-2.5 text-xs border-rose-300 bg-rose-50 text-rose-800 rounded-xl">
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              )}

              <form onSubmit={handleSubmit} className="space-y-4">
                {mode === 'register' && (
                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1.5">
                      <Label htmlFor="auth-first-name" className="text-xs font-semibold text-slate-700">
                        Họ
                      </Label>
                      <Input
                        id="auth-first-name"
                        value={firstName}
                        onChange={(e) => setFirstName(e.target.value)}
                        placeholder="Nguyễn"
                        className="h-11 rounded-xl border-slate-200 bg-white text-sm text-slate-900 placeholder:text-slate-400 focus-visible:ring-slate-900"
                        required
                      />
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="auth-last-name" className="text-xs font-semibold text-slate-700">
                        Tên
                      </Label>
                      <Input
                        id="auth-last-name"
                        value={lastName}
                        onChange={(e) => setLastName(e.target.value)}
                        placeholder="Minh"
                        className="h-11 rounded-xl border-slate-200 bg-white text-sm text-slate-900 placeholder:text-slate-400 focus-visible:ring-slate-900"
                        required
                      />
                    </div>
                  </div>
                )}

                <div className="space-y-1.5">
                  <Label htmlFor="auth-email" className="text-xs font-semibold text-slate-700">
                    {mode === 'login' ? 'Email hoặc tên tài khoản' : 'Email đăng nhập'}
                  </Label>
                  <Input
                    id="auth-email"
                    type={mode === 'register' ? 'email' : 'text'}
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="ten@example.com"
                    className="h-11 rounded-xl border-slate-200 bg-white text-sm text-slate-900 placeholder:text-slate-400 focus-visible:ring-slate-900"
                    required
                  />
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <Label htmlFor="auth-password" className="text-xs font-semibold text-slate-700">
                      Mật khẩu
                    </Label>
                    {mode === 'login' && (
                      <button
                        type="button"
                        onClick={() => setInfoModal('forgot')}
                        className="text-xs font-semibold text-slate-500 hover:text-slate-900 underline underline-offset-2"
                      >
                        Quên mật khẩu?
                      </button>
                    )}
                  </div>
                  <div className="relative">
                    <Input
                      id="auth-password"
                      type={showPassword ? 'text' : 'password'}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="Nhập mật khẩu"
                      className="h-11 pr-11 rounded-xl border-slate-200 bg-white text-sm text-slate-900 placeholder:text-slate-400 focus-visible:ring-slate-900"
                      minLength={mode === 'register' ? 8 : 1}
                      required
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword((v) => !v)}
                      className="absolute right-3.5 top-3.5 text-slate-400 hover:text-slate-700"
                      aria-label="Hiện hoặc ẩn mật khẩu"
                    >
                      {showPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                    </button>
                  </div>
                  {mode === 'register' && (
                    <p className="text-[11px] text-slate-500">
                      Tối thiểu 8 ký tự, gồm cả chữ cái và chữ số.
                    </p>
                  )}
                </div>

                {mode === 'register' && (
                  <>
                    <div className="space-y-1.5">
                      <Label htmlFor="auth-confirm-password" className="text-xs font-semibold text-slate-700">
                        Xác nhận mật khẩu
                      </Label>
                      <div className="relative">
                        <Input
                          id="auth-confirm-password"
                          type={showConfirmPassword ? 'text' : 'password'}
                          value={confirmPassword}
                          onChange={(e) => setConfirmPassword(e.target.value)}
                          placeholder="Nhập lại mật khẩu"
                          className="h-11 pr-11 rounded-xl border-slate-200 bg-white text-sm text-slate-900 placeholder:text-slate-400 focus-visible:ring-slate-900"
                          minLength={8}
                          required
                        />
                        <button
                          type="button"
                          onClick={() => setShowConfirmPassword((v) => !v)}
                          className="absolute right-3.5 top-3.5 text-slate-400 hover:text-slate-700"
                          aria-label="Hiện hoặc ẩn mật khẩu xác nhận"
                        >
                          {showConfirmPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                        </button>
                      </div>
                    </div>

                    <label className="flex items-start gap-2.5 text-xs text-slate-600 cursor-pointer select-none pt-0.5">
                      <input
                        type="checkbox"
                        checked={agreeTerms}
                        onChange={(e) => setAgreeTerms(e.target.checked)}
                        className="mt-0.5 h-4 w-4 rounded border-slate-300 accent-[#0B0F19]"
                      />
                      <span className="leading-relaxed">
                        Tôi đồng ý với{' '}
                        <button
                          type="button"
                          onClick={() => setInfoModal('terms')}
                          className="font-semibold text-slate-900 underline underline-offset-2 hover:text-[#D97706]"
                        >
                          Điều khoản dịch vụ
                        </button>{' '}
                        và{' '}
                        <button
                          type="button"
                          onClick={() => setInfoModal('privacy')}
                          className="font-semibold text-slate-900 underline underline-offset-2 hover:text-[#D97706]"
                        >
                          Chính sách bảo mật
                        </button>
                      </span>
                    </label>
                  </>
                )}

                <Button
                  type="submit"
                  className="w-full h-11 rounded-xl bg-[#0B0F19] text-sm font-bold text-white shadow-sm hover:bg-slate-800 active:scale-[0.99] transition-all"
                  disabled={loading}
                >
                  {loading ? (
                    'Đang vào rạp...'
                  ) : (
                    <span className="inline-flex items-center gap-2">
                      {mode === 'login' ? 'Đăng nhập để xem phim' : 'Tạo tài khoản miễn phí'}
                      <ArrowRight size={16} className="text-[#F59E0B]" />
                    </span>
                  )}
                </Button>
              </form>
            </div>
          </div>
        </div>

        <div className="pt-4 flex items-center justify-center gap-2 text-xs text-slate-400">
          <ShieldCheck size={14} className="text-slate-400" />
          <span>SynapseCinema · Xem phim tuyển chọn &amp; Cộng đồng điện ảnh</span>
        </div>
      </main>

      {/* Clean Interactive Policy / Recovery Modal */}
      {infoModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
        >
          <div className="syn-pop-in w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="font-display text-lg font-bold text-slate-950 flex items-center gap-2">
                {infoModal === 'forgot' && <KeyRound size={18} className="text-[#D97706]" />}
                {infoModal === 'terms' && 'Điều khoản sử dụng SynapseCinema'}
                {infoModal === 'privacy' && 'Chính sách bảo mật & Quyền riêng tư'}
                {infoModal === 'forgot' && 'Khôi phục mật khẩu tài khoản'}
              </h3>
              <button
                type="button"
                onClick={() => setInfoModal(null)}
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                aria-label="Đóng"
              >
                <X size={17} />
              </button>
            </div>

            {infoModal === 'terms' && (
              <div className="space-y-2.5 text-sm leading-relaxed text-slate-600">
                <p>1. Bình luận công khai dưới các tác phẩm cần tôn trọng người xem khác; vui lòng tích chọn cảnh báo <strong>Spoiler</strong> khi bàn luận về đoạn kết hoặc tình tiết bất ngờ.</p>
                <p>2. Không đăng nội dung spam, liên kết lừa đảo hoặc thông tin nhạy cảm cá nhân lên khung chat công khai.</p>
                <p>3. Mọi thắc mắc giao dịch hoặc khiếu nại gói xem được xử lý riêng tư qua kênh <strong>Chat riêng với hỗ trợ</strong>.</p>
              </div>
            )}

            {infoModal === 'privacy' && (
              <div className="space-y-2.5 text-sm leading-relaxed text-slate-600">
                <p>1. Mật khẩu được băm an toàn bằng PBKDF2-HMAC-SHA256 kèm salt ngẫu nhiên; phiên đăng nhập giới hạn thời gian và có thể thu hồi từ trang Tài khoản.</p>
                <p>2. Dữ liệu chat hỗ trợ riêng tư hoàn toàn tách biệt khỏi luồng bình luận công khai và không chia sẻ sang người dùng khác.</p>
                <p>3. Danh sách phim yêu thích và tiến độ đang xem chỉ phục vụ đồng bộ trải nghiệm cá nhân của chính bạn.</p>
              </div>
            )}

            {infoModal === 'forgot' && (
              <div className="space-y-2.5 text-sm leading-relaxed text-slate-600">
                <p>Tại môi trường local, tài khoản được lưu trong SQLite và chưa kích hoạt gửi email OTP đặt lại mật khẩu tự động.</p>
                <p>Nếu bạn quên mật khẩu cũ, bạn có thể đổi sang <strong>Tạo tài khoản</strong> mới trong 30 giây, hoặc nhờ Quản trị viên đặt lại quyền truy cập; sau khi đăng nhập bạn cũng có thể tự đổi mật khẩu ngay trong mục <strong>Tài khoản</strong>.</p>
              </div>
            )}

            <div className="flex justify-end pt-2">
              <Button
                type="button"
                onClick={() => setInfoModal(null)}
                className="h-9 rounded-xl bg-[#0B0F19] px-4 text-xs font-bold text-white hover:bg-slate-800"
              >
                Đã hiểu
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
