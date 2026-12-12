import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  ArrowRight,
  BookmarkCheck,
  CalendarClock,
  CheckCircle2,
  Clapperboard,
  Clock3,
  EyeOff,
  Film,
  Heart,
  Headphones,
  MessageCircle,
  Play,
  Sparkles,
  Tv,
} from 'lucide-react';
import { Button } from '@/components/ui/button';

interface LandingPageProps {
  onNavigateAuth: (mode: 'login' | 'register') => void;
}

interface SpotlightFilm {
  id: string;
  code: string;
  title: string;
  genre: string;
  duration: string;
  releaseNote: string;
  synopsis: string;
  image: string;
  moodTag: string;
}

const SPOTLIGHT_FILMS: SpotlightFilm[] = [
  {
    id: 'watch-night',
    code: 'TUYỂN TẬP ĐẶC BIỆT',
    title: 'Chuyến Xe Cuối',
    genre: 'Tâm lý · Chính kịch',
    duration: '108 phút · HD & 4K',
    releaseNote: 'Đang chiếu trọn bộ',
    synopsis:
      'Một chuyến xe đêm xuyên sương mù kết nối những hành khách xa lạ, nơi từng câu chuyện cũ dần hé lộ trước bình minh.',
    image: '/cinema/cinema-night-hero.jpg',
    moodTag: 'Ấm áp · Giàu chiều sâu',
  },
  {
    id: 'sleep-city',
    code: 'FILM003',
    title: 'Thành Phố Không Ngủ',
    genre: 'Hành động · Hình sự',
    duration: '8 tập · 45 phút/tập',
    releaseNote: 'Tập mới 20:00 Thứ 6',
    synopsis:
      'Một cuộc truy vết căng thẳng xuyên qua những tuyến phố rực đèn giữa lòng đô thị sau cơn mưa lớn.',
    image: '/cinema/city.webp',
    moodTag: 'Kịch tính · Nhịp nhanh',
  },
  {
    id: 'frost-glow',
    code: 'FILM001',
    title: 'Frost & Glow',
    genre: 'Hoạt hình · Phiêu lưu',
    duration: '94 phút · Lồng tiếng & Phụ đề',
    releaseNote: 'Phù hợp gia đình',
    synopsis:
      'Hành trình vượt qua dãy núi tuyết trắng của những người bạn nhỏ để mang ánh sáng trở lại thung lũng.',
    image: '/cinema/peaks.webp',
    moodTag: 'Gia đình · Cuối tuần',
  },
  {
    id: 'summer-diary',
    code: 'FILM004',
    title: 'Nhật Ký Mùa Hạ',
    genre: 'Tình cảm · Thanh xuân',
    duration: '112 phút · Full HD',
    releaseNote: 'Yêu thích tuần này',
    synopsis:
      'Những lá thư viết vội bên bờ biển xanh đưa nhóm bạn cũ trở về mùa hè đáng nhớ nhất tuổi đôi mươi.',
    image: '/cinema/coast.webp',
    moodTag: 'Nhẹ nhàng · Lãng mạn',
  },
];

const CURATED_COLLECTIONS = [
  {
    title: 'Chuyến Xe Cuối',
    subtitle: 'Tâm lý · Khán giả chấm 9.1/10',
    description: 'Chuyến xe đêm và những câu chuyện lặng lẽ nhưng chạm đến cảm xúc người xem.',
    image: '/cinema/cinema-theater-auth.jpg',
    meta: 'Phim lẻ · 108 phút',
  },
  {
    title: 'Thành Phố Không Ngủ',
    subtitle: 'Hành động · Loạt phim ăn khách',
    description: 'Những màn rượt đuổi nghẹt thở qua các ngã tư ánh đèn và mưa đêm đô thị.',
    image: '/cinema/city.webp',
    meta: '8 tập · Phát định kỳ',
  },
  {
    title: 'Frost & Glow',
    subtitle: 'Hoạt hình · Cả gia đình cùng xem',
    description: 'Hành trình vượt băng giá rực rỡ sắc màu của những người bạn nhỏ dũng cảm.',
    image: '/cinema/peaks.webp',
    meta: 'Lồng tiếng Việt · 94 phút',
  },
  {
    title: 'Bên Kia Khu Rừng',
    subtitle: 'Bí ẩn · Đêm khuya hồi hộp',
    description: 'Một nhóm bạn trẻ lạc lối trong khu rừng thông mất tín hiệu và bí mật bị chôn giấu.',
    image: '/cinema/forest.webp',
    meta: 'Phim lẻ · 102 phút',
  },
];

type ExperienceTabId = 'community' | 'schedule' | 'support';

const EXPERIENCE_TABS: {
  id: ExperienceTabId;
  label: string;
  headline: string;
  summary: string;
  bullets: string[];
}[] = [
  {
    id: 'community',
    label: 'Bình luận không spoil',
    headline: 'Đọc cảm nhận thật của cộng đồng mà không lộ đoạn kết.',
    summary:
      'Bình luận dưới mỗi bộ phim được sắp theo từng tập và tự động che các đoạn tiết lộ tình tiết quan trọng để người xem sau vẫn giữ nguyên hứng thú.',
    bullets: [
      'Gắn thẻ bình luận theo đúng tập bạn đang xem',
      'Tách riêng phản ánh kỹ thuật để không làm loãng nhận xét về phim',
      'Lưu những câu thoại hoặc nhạc phim hay được nhiều khán giả nhắc tới',
    ],
  },
  {
    id: 'schedule',
    label: 'Lịch tập & Lưu xem sau',
    headline: 'Biết chính xác giờ phát sóng tập mới chỉ trong một chạm.',
    summary:
      'Mọi bộ phim nhiều tập đều hiển thị rõ giờ lên sóng dự kiến, lịch phát hành từng tuần và danh sách phim bạn đang theo dõi dở.',
    bullets: [
      'Nhắc lịch phát sóng 20:00 các tối cuối tuần',
      'Tiếp tục xem đúng phút đang dừng giữa điện thoại và máy tính',
      'Gợi ý danh sách phim hợp tâm trạng cho tối rảnh rỗi',
    ],
  },
  {
    id: 'support',
    label: 'Hỗ trợ xem mượt 24/7',
    headline: 'Gặp vấn đề chất lượng phát hay gói xem đều được giải đáp ngay.',
    summary:
      'Ngay dưới trình phát có mục hỏi đáp nhanh về phụ đề, độ phân giải, thiết bị hỗ trợ hoặc phản hồi sự cố kết nối để không gián đoạn mạch phim.',
    bullets: [
      'Hướng dẫn tối ưu chất lượng hình ảnh theo tốc độ mạng hiện tại',
      'Tra cứu nhanh quyền lợi gói cước và số thiết bị đăng nhập',
      'Chuyển tiếp nhân viên hỗ trợ trực tiếp khi cần kiểm tra giao dịch',
    ],
  },
];

const VIEWER_FAQ = [
  {
    q: 'Tôi có thể xem thử phim và đọc bình luận cộng đồng miễn phí không?',
    a: 'Bạn chỉ cần tạo tài khoản trong vài giây là có thể duyệt toàn bộ thư viện phim, theo dõi lịch chiếu và tham gia bình luận dưới từng tác phẩm.',
  },
  {
    q: 'Làm sao để tránh vô tình đọc phải bình luận tiết lộ cái kết?',
    a: 'Các bình luận bàn sâu về tình tiết cuối hoặc chưa xem hết tập mới đều có cảnh báo che nội dung rõ ràng để bạn chủ động chọn mở.',
  },
  {
    q: 'Nếu đang xem bị giật hình hoặc sai phụ đề thì báo ở đâu?',
    a: 'Bạn có thể gửi góp ý trực tiếp ngay bên dưới trang phim hoặc nhắn trong khung hỗ trợ nhanh để đội ngũ kỹ thuật kiểm tra ngay.',
  },
];

function useInViewOnce() {
  const ref = useRef<HTMLDivElement | null>(null);
  const [visible, setVisible] = useState(() => typeof IntersectionObserver === 'undefined');

  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === 'undefined') return;
    const obs = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) {
          setVisible(true);
          obs.disconnect();
        }
      },
      { threshold: 0.12 },
    );
    obs.observe(el);
    return () => obs.disconnect();
  }, []);

  return { ref, visible };
}

function RevealBlock({ children, className = '' }: { children: ReactNode; className?: string }) {
  const { ref, visible } = useInViewOnce();
  return (
    <div
      ref={ref}
      className={`transition-all duration-700 ease-out ${
        visible ? 'opacity-100 translate-y-0' : 'opacity-0 translate-y-5'
      } ${className}`}
    >
      {children}
    </div>
  );
}

export default function LandingPage({ onNavigateAuth }: LandingPageProps) {
  const [spotlightId, setSpotlightId] = useState<string>(SPOTLIGHT_FILMS[0].id);
  const [activeExpTab, setActiveExpTab] = useState<ExperienceTabId>('community');
  const [revealSpoiler, setRevealSpoiler] = useState(false);

  const currentFilm = SPOTLIGHT_FILMS.find((f) => f.id === spotlightId) ?? SPOTLIGHT_FILMS[0];
  const currentExp = EXPERIENCE_TABS.find((t) => t.id === activeExpTab) ?? EXPERIENCE_TABS[0];

  return (
    <div className="min-h-screen bg-white text-slate-900 font-sans selection:bg-[#0B0F19] selection:text-[#F59E0B]">
      {/* Crisp Flat Sticky Header (Zero Gradients) */}
      <header className="sticky top-0 z-40 border-b border-slate-200/90 bg-white/95 backdrop-blur-md">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-4 px-5 sm:px-8">
          <a href="#top" className="flex items-center gap-2.5 group">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-[#0B0F19] text-[#F59E0B] shadow-sm transition-transform duration-200 group-hover:scale-105">
              <Clapperboard size={17} />
            </span>
            <div className="flex items-center gap-2">
              <span className="font-display text-lg font-extrabold tracking-tight text-slate-950">
                SynapseCinema
              </span>
              <span className="hidden sm:inline-block rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-amber-800">
                Rạp trực tuyến
              </span>
            </div>
          </a>

          <nav className="hidden md:flex items-center gap-7 text-[13px] font-semibold text-slate-600">
            <a href="#tuyen-tap" className="hover:text-slate-950 transition-colors">
              Tuyển tập phim
            </a>
            <a href="#trai-nghiem" className="hover:text-slate-950 transition-colors">
              Trải nghiệm khán giả
            </a>
            <a href="#hoi-dap" className="hover:text-slate-950 transition-colors">
              Hỏi đáp nhanh
            </a>
          </nav>

          <div className="flex items-center gap-2.5">
            <Button
              type="button"
              variant="ghost"
              onClick={() => onNavigateAuth('login')}
              className="h-9 rounded-xl px-4 text-xs font-bold text-slate-700 hover:bg-slate-100 hover:text-slate-950"
            >
              Đăng nhập
            </Button>
            <Button
              type="button"
              onClick={() => onNavigateAuth('register')}
              className="h-9 rounded-xl bg-[#0B0F19] px-4 text-xs font-bold text-white shadow-sm hover:bg-slate-800 active:scale-[0.98] transition-all"
            >
              Bắt đầu xem phim
              <ArrowRight size={14} className="ml-1.5 text-[#F59E0B]" />
            </Button>
          </div>
        </div>
      </header>

      {/* Hero Section: Expansive Lifestyle Cinema + Real Film Switcher */}
      <section id="top" className="border-b border-slate-200/80 bg-[#F8FAFC]">
        <div className="mx-auto max-w-7xl px-5 sm:px-8 pt-12 pb-16 lg:pt-16 lg:pb-24">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-10 lg:gap-12 items-center">
            {/* Left Copy Column */}
            <div className="lg:col-span-5 space-y-6">
              <div className="syn-fade-up inline-flex items-center gap-2 rounded-full border border-slate-200 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 shadow-sm">
                <Film size={14} className="text-[#D97706]" />
                Kho phim Việt &amp; quốc tế chọn lọc mỗi tuần
              </div>

              <h1 className="syn-fade-up syn-delay-1 font-display text-4xl sm:text-5xl xl:text-[52px] font-extrabold leading-[1.09] tracking-[-0.03em] text-slate-950">
                Rạp chiếu ấm cúng cho người{' '}
                <span className="text-[#D97706]">mê điện ảnh.</span>
              </h1>

              <p className="syn-fade-up syn-delay-2 text-base leading-relaxed text-slate-600 max-w-xl">
                Thưởng thức hàng trăm bộ phim lẻ và series nhiều tập chất lượng cao, theo dõi lịch chiếu mới nhất và bàn luận cùng cộng đồng mà không sợ bị tiết lộ trước đoạn kết.
              </p>

              <div className="syn-fade-up syn-delay-3 flex flex-wrap items-center gap-3 pt-1">
                <Button
                  type="button"
                  onClick={() => onNavigateAuth('login')}
                  className="h-12 rounded-xl bg-[#0B0F19] px-6 text-sm font-bold text-white shadow-md hover:bg-slate-800 active:scale-[0.98] transition-all"
                >
                  <Play size={15} className="mr-2 fill-[#F59E0B] text-[#F59E0B]" />
                  Vào xem phim ngay
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => onNavigateAuth('register')}
                  className="h-12 rounded-xl border-slate-300 bg-white px-5 text-sm font-semibold text-slate-700 hover:border-slate-900 hover:text-slate-950 transition-colors"
                >
                  Tạo tài khoản miễn phí
                </Button>
              </div>

              {/* Real Viewer Metrics */}
              <div className="syn-fade-up syn-delay-4 grid grid-cols-3 gap-4 border-t border-slate-200 pt-6">
                <div>
                  <div className="font-display text-2xl font-extrabold text-slate-950 tabular-nums">
                    540+
                  </div>
                  <div className="text-xs text-slate-500 mt-0.5">Phim lẻ &amp; series</div>
                </div>
                <div>
                  <div className="font-display text-2xl font-extrabold text-slate-950 tabular-nums">
                    8 thể loại
                  </div>
                  <div className="text-xs text-slate-500 mt-0.5">Đa dạng tâm trạng</div>
                </div>
                <div>
                  <div className="font-display text-2xl font-extrabold text-[#D97706] tabular-nums">
                    4K · HD
                  </div>
                  <div className="text-xs text-slate-500 mt-0.5">Phụ đề &amp; lồng tiếng</div>
                </div>
              </div>
            </div>

            {/* Right Column: Expansive Living Cinema Frame (Zero Gradients) */}
            <div className="lg:col-span-7 syn-pop-in">
              <div className="overflow-hidden rounded-3xl border border-slate-200 bg-[#0B0F19] shadow-[0_32px_72px_-20px_rgba(15,23,42,0.28)]">
                {/* Expansive Vivid Cinema Image */}
                <div className="relative h-[300px] sm:h-[380px] xl:h-[430px] w-full overflow-hidden bg-[#0B0F19]">
                  <img
                    key={currentFilm.image}
                    src={currentFilm.image}
                    alt={currentFilm.title}
                    className="syn-breath h-full w-full object-cover object-center transition-opacity duration-500"
                  />

                  <div className="absolute top-4 left-4 right-4 flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-[#0B0F19]/90 px-3 py-1.5 text-[11px] font-bold uppercase tracking-wider text-[#FBBF24] backdrop-blur-md">
                      <Sparkles size={12} /> {currentFilm.releaseNote}
                    </span>
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-[#0B0F19]/90 px-3 py-1.5 text-xs font-medium text-white backdrop-blur-md">
                      <Tv size={13} className="text-[#FBBF24]" /> {currentFilm.moodTag}
                    </span>
                  </div>
                </div>

                {/* Solid Dark Architectural Movie Bar */}
                <div className="border-t border-white/10 bg-[#0B0F19] p-6 sm:p-7 text-white space-y-5">
                  <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4">
                    <div key={currentFilm.id} className="syn-pop-in space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2 text-xs font-semibold text-[#FBBF24]">
                        <span>{currentFilm.genre}</span>
                        <span className="text-slate-500">·</span>
                        <span className="text-slate-300">{currentFilm.duration}</span>
                      </div>
                      <h2 className="font-display text-2xl font-extrabold tracking-tight text-white">
                        {currentFilm.title}
                      </h2>
                      <p className="text-sm leading-relaxed text-slate-300 max-w-xl">
                        {currentFilm.synopsis}
                      </p>
                    </div>

                    <Button
                      type="button"
                      onClick={() => onNavigateAuth('login')}
                      className="shrink-0 h-10 rounded-xl bg-[#D97706] px-4 text-xs font-bold text-white hover:bg-[#B45309] transition-colors"
                    >
                      <Play size={14} className="mr-1.5 fill-white" /> Xem phim này
                    </Button>
                  </div>

                  {/* Film Switcher Strip */}
                  <div className="flex flex-wrap items-center gap-2 border-t border-white/10 pt-4">
                    {SPOTLIGHT_FILMS.map((film) => {
                      const active = film.id === currentFilm.id;
                      return (
                        <button
                          key={film.id}
                          type="button"
                          onClick={() => setSpotlightId(film.id)}
                          className={`rounded-xl px-3.5 py-2 text-xs font-semibold transition-all duration-150 ${
                            active
                              ? 'bg-white text-slate-950 shadow-sm'
                              : 'border border-white/15 bg-[#151D2F] text-slate-300 hover:border-white/30 hover:text-white'
                          }`}
                        >
                          {film.title}
                        </button>
                      );
                    })}
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Section 2: Expansive Curated Film Photography Grid */}
      <section id="tuyen-tap" className="bg-white py-20 lg:py-24 border-b border-slate-200/80">
        <div className="mx-auto max-w-7xl px-5 sm:px-8">
          <RevealBlock>
            <div className="flex flex-col md:flex-row md:items-end justify-between gap-4 mb-12">
              <div className="max-w-2xl space-y-2.5">
                <div className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-[#D97706]">
                  <Clapperboard size={14} /> Tuyển tập nổi bật trong tuần
                </div>
                <h2 className="font-display text-3xl sm:text-4xl font-extrabold tracking-tight text-slate-950">
                  Mỗi tối một thể loại, sẵn sàng cho mọi tâm trạng.
                </h2>
                <p className="text-base text-slate-600">
                  Từ phim tâm lý lắng đọng, hành động nhịp nhanh đến hoạt hình cuối tuần — chọn ngay tác phẩm phù hợp với buổi tối của bạn.
                </p>
              </div>

              <Button
                type="button"
                variant="outline"
                onClick={() => onNavigateAuth('login')}
                className="self-start md:self-auto h-10 rounded-xl border-slate-300 bg-white px-4 text-xs font-bold text-slate-800 hover:border-slate-950"
              >
                Mở toàn bộ kho phim <ArrowRight size={14} className="ml-1.5" />
              </Button>
            </div>
          </RevealBlock>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-7">
            {CURATED_COLLECTIONS.map((item) => (
              <RevealBlock key={item.title}>
                <article
                  onClick={() => onNavigateAuth('login')}
                  className="group cursor-pointer overflow-hidden rounded-3xl border border-slate-200 bg-[#0B0F19] text-white shadow-[0_18px_48px_-20px_rgba(15,23,42,0.22)] hover:-translate-y-1 transition-all duration-300"
                >
                  <div className="aspect-[16/10] w-full overflow-hidden bg-slate-900">
                    <img
                      src={item.image}
                      alt={item.title}
                      className="h-full w-full object-cover object-center transition-transform duration-500 ease-out group-hover:scale-[1.04]"
                    />
                  </div>
                  <div className="p-6 sm:p-7 space-y-3 border-t border-white/10">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-bold text-[#FBBF24]">{item.subtitle}</span>
                      <span className="rounded-lg bg-[#161F33] px-2.5 py-1 text-[11px] font-medium text-slate-300 border border-white/10">
                        {item.meta}
                      </span>
                    </div>
                    <h3 className="font-display text-2xl font-extrabold text-white group-hover:text-[#FBBF24] transition-colors">
                      {item.title}
                    </h3>
                    <p className="text-sm leading-relaxed text-slate-300">{item.description}</p>
                    <div className="pt-2 inline-flex items-center gap-1.5 text-xs font-bold text-white">
                      Vào xem phim <ArrowRight size={14} className="text-[#F59E0B] transition-transform group-hover:translate-x-1" />
                    </div>
                  </div>
                </article>
              </RevealBlock>
            ))}
          </div>
        </div>
      </section>

      {/* Section 3: Viewer Experience Tabs (100% Audience-Focused, Zero Tech Jargon) */}
      <section id="trai-nghiem" className="bg-[#F8FAFC] py-20 lg:py-24 border-b border-slate-200/80">
        <div className="mx-auto max-w-7xl px-5 sm:px-8">
          <RevealBlock>
            <div className="max-w-2xl space-y-2.5 mb-10">
              <div className="text-xs font-bold uppercase tracking-wider text-[#D97706]">
                Trải nghiệm xem phim trọn vẹn
              </div>
              <h2 className="font-display text-3xl sm:text-4xl font-extrabold tracking-tight text-slate-950">
                Thiết kế cho cảm xúc khi xem, không làm phiền bạn.
              </h2>
            </div>
          </RevealBlock>

          {/* Interactive Flat Switcher */}
          <div className="flex flex-wrap gap-2.5 mb-8">
            {EXPERIENCE_TABS.map((tab) => {
              const active = tab.id === activeExpTab;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveExpTab(tab.id)}
                  className={`rounded-xl px-4 py-2.5 text-xs sm:text-sm font-bold transition-all duration-150 ${
                    active
                      ? 'bg-[#0B0F19] text-white shadow-sm'
                      : 'border border-slate-200 bg-white text-slate-600 hover:border-slate-400 hover:text-slate-950'
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>

          <div
            key={currentExp.id}
            className="syn-pop-in grid grid-cols-1 lg:grid-cols-12 gap-8 items-stretch rounded-3xl border border-slate-200 bg-white p-6 sm:p-10 shadow-[0_24px_60px_-24px_rgba(15,23,42,0.10)]"
          >
            {/* Left Detail Column */}
            <div className="lg:col-span-6 flex flex-col justify-between space-y-6">
              <div className="space-y-4">
                <h3 className="font-display text-2xl sm:text-3xl font-extrabold leading-snug text-slate-950">
                  {currentExp.headline}
                </h3>
                <p className="text-sm sm:text-base leading-relaxed text-slate-600">
                  {currentExp.summary}
                </p>
              </div>

              <ul className="space-y-3 border-t border-slate-100 pt-5">
                {currentExp.bullets.map((b) => (
                  <li key={b} className="flex items-start gap-2.5 text-sm text-slate-700">
                    <CheckCircle2 size={17} className="mt-0.5 shrink-0 text-emerald-600" />
                    <span>{b}</span>
                  </li>
                ))}
              </ul>

              <div className="pt-2">
                <Button
                  type="button"
                  onClick={() => onNavigateAuth('register')}
                  className="h-11 rounded-xl bg-[#0B0F19] px-5 text-xs font-bold text-white hover:bg-slate-800"
                >
                  Dùng thử không gian phim ngay <ArrowRight size={14} className="ml-1.5 text-[#F59E0B]" />
                </Button>
              </div>
            </div>

            {/* Right Interactive Preview Visual */}
            <div className="lg:col-span-6 flex flex-col justify-between rounded-2xl border border-slate-200 bg-[#0B0F19] p-6 text-white space-y-4">
              {activeExpTab === 'community' && (
                <>
                  <div className="flex items-center justify-between text-xs text-slate-400 border-b border-white/10 pb-3">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-white">
                      <MessageCircle size={14} className="text-[#F59E0B]" /> Thảo luận · Chuyến Xe Cuối
                    </span>
                    <span className="text-emerald-400 font-medium">An toàn không spoil</span>
                  </div>

                  <div className="space-y-3">
                    <div className="rounded-xl border border-white/10 bg-[#141C2E] p-4 space-y-2">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-bold text-white">Minh Anh · Tập 1</span>
                        <span className="inline-flex items-center gap-1 text-[#FBBF24]">
                          <Heart size={12} className="fill-[#FBBF24]" /> 128
                        </span>
                      </div>
                      <p className="text-sm text-slate-200">
                        “Đoạn nhạc piano lúc chuyến xe rời bến nghe nổi da gà thật sự, quay góc rộng đẹp quá.”
                      </p>
                    </div>

                    <div className="rounded-xl border border-amber-500/30 bg-[#171E2E] p-4 space-y-2.5">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-bold text-[#FBBF24]">
                          Hoàng Nam · Bàn về cái kết
                        </span>
                        <button
                          type="button"
                          onClick={() => setRevealSpoiler((v) => !v)}
                          className="inline-flex items-center gap-1 rounded-lg border border-white/15 bg-[#0B0F19] px-2.5 py-1 text-[11px] font-semibold text-white hover:border-[#F59E0B]"
                        >
                          <EyeOff size={12} />
                          {revealSpoiler ? 'Ẩn lại' : 'Bấm để xem'}
                        </button>
                      </div>
                      <p className="text-sm text-slate-300">
                        {revealSpoiler
                          ? 'Hóa ra người cầm chiếc đồng hồ cũ chính là nhân vật mở nút thắt ở sân ga cuối cùng.'
                          : 'Bình luận này nhắc đến tình tiết kết phim và đang được che lại để bạn không đọc nhầm.'}
                      </p>
                    </div>
                  </div>
                </>
              )}

              {activeExpTab === 'schedule' && (
                <>
                  <div className="flex items-center justify-between text-xs text-slate-400 border-b border-white/10 pb-3">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-white">
                      <CalendarClock size={14} className="text-[#F59E0B]" /> Lịch phát sóng tuần này
                    </span>
                    <span className="text-[#FBBF24]">Giờ Việt Nam (GMT+7)</span>
                  </div>
                  <div className="space-y-3">
                    {[
                      { day: 'Thứ 6 · 20:00', film: 'Thành Phố Không Ngủ — Tập 6', tag: 'Sắp chiếu' },
                      { day: 'Thứ 7 · 19:30', film: 'Frost & Glow (Bản đặc biệt)', tag: 'Gia đình' },
                      { day: 'Chủ nhật · 20:00', film: 'Chuyến Xe Cuối — Hậu trường', tag: 'Đã lưu' },
                    ].map((row) => (
                      <div
                        key={row.film}
                        className="flex items-center justify-between gap-3 rounded-xl border border-white/10 bg-[#141C2E] px-4 py-3.5"
                      >
                        <div>
                          <div className="text-xs font-semibold text-[#FBBF24]">{row.day}</div>
                          <div className="text-sm font-bold text-white mt-0.5">{row.film}</div>
                        </div>
                        <span className="inline-flex items-center gap-1 rounded-lg bg-[#0B0F19] border border-white/15 px-2.5 py-1 text-[11px] font-semibold text-slate-200">
                          <BookmarkCheck size={12} className="text-emerald-400" /> {row.tag}
                        </span>
                      </div>
                    ))}
                  </div>
                </>
              )}

              {activeExpTab === 'support' && (
                <>
                  <div className="flex items-center justify-between text-xs text-slate-400 border-b border-white/10 pb-3">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-white">
                      <Headphones size={14} className="text-[#F59E0B]" /> Góc hỗ trợ khán giả
                    </span>
                    <span className="inline-flex items-center gap-1 text-emerald-400">
                      <Clock3 size={12} /> Phản hồi nhanh
                    </span>
                  </div>
                  <div className="space-y-3 text-sm">
                    <div className="ml-auto max-w-[85%] rounded-2xl bg-[#1E293B] px-4 py-3 text-slate-100">
                      Cho mình hỏi phim Thành Phố Không Ngủ tập mới chiếu lúc mấy giờ ạ?
                    </div>
                    <div className="mr-auto max-w-[90%] rounded-2xl border border-amber-500/30 bg-[#141C2E] px-4 py-3 text-slate-200">
                      <div className="text-[11px] font-bold text-[#FBBF24] mb-1">
                        Hỗ trợ SynapseCinema
                      </div>
                      Tập mới của Thành Phố Không Ngủ lên sóng lúc 20:00 tối Thứ 6 hàng tuần kèm phụ đề tiếng Việt đầy đủ nhé bạn.
                    </div>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      </section>

      {/* Section 4: Clean FAQ + Obsidian Closing CTA */}
      <section id="hoi-dap" className="bg-white py-20 lg:py-24">
        <div className="mx-auto max-w-7xl px-5 sm:px-8 space-y-16">
          <RevealBlock>
            <div className="max-w-2xl space-y-2 mb-10">
              <div className="text-xs font-bold uppercase tracking-wider text-[#D97706]">
                Giải đáp nhanh
              </div>
              <h2 className="font-display text-3xl sm:text-4xl font-extrabold tracking-tight text-slate-950">
                Mọi điều bạn cần biết trước giờ chiếu.
              </h2>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
              {VIEWER_FAQ.map((item) => (
                <div
                  key={item.q}
                  className="rounded-2xl border border-slate-200 bg-[#F8FAFC] p-6 space-y-3 hover:border-slate-300 transition-colors"
                >
                  <h3 className="font-display text-lg font-bold leading-snug text-slate-950">
                    {item.q}
                  </h3>
                  <p className="text-sm leading-relaxed text-slate-600">{item.a}</p>
                </div>
              ))}
            </div>
          </RevealBlock>

          {/* Obsidian Final Invitation */}
          <RevealBlock>
            <div className="rounded-3xl bg-[#0B0F19] p-8 sm:p-14 text-white flex flex-col lg:flex-row lg:items-center justify-between gap-8 shadow-[0_32px_72px_-20px_rgba(15,23,42,0.35)]">
              <div className="max-w-2xl space-y-3">
                <span className="inline-flex items-center gap-1.5 rounded-full bg-[#D97706] px-3 py-1 text-[11px] font-bold uppercase tracking-wider text-white">
                  <Film size={12} /> Sẵn sàng cho tối nay
                </span>
                <h2 className="font-display text-3xl sm:text-4xl font-extrabold tracking-tight text-white">
                  Chọn một bộ phim hay và thư giãn ngay bây giờ.
                </h2>
                <p className="text-base text-slate-300">
                  Đăng nhập bằng tài khoản của bạn hoặc tạo tài khoản mới chỉ trong vài giây để bắt đầu khám phá kho phim SynapseCinema.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-3 shrink-0">
                <Button
                  type="button"
                  onClick={() => onNavigateAuth('login')}
                  className="h-12 rounded-xl bg-[#D97706] px-6 text-sm font-bold text-white hover:bg-[#B45309] transition-colors"
                >
                  Đăng nhập xem phim
                  <ArrowRight size={16} className="ml-2" />
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => onNavigateAuth('register')}
                  className="h-12 rounded-xl border-white/20 bg-[#151D2F] px-6 text-sm font-semibold text-white hover:bg-[#1E293B] hover:text-white"
                >
                  Tạo tài khoản mới
                </Button>
              </div>
            </div>
          </RevealBlock>
        </div>
      </section>

      {/* Clean Minimal Cinema Footer */}
      <footer className="border-t border-slate-200 bg-[#F8FAFC] py-8">
        <div className="mx-auto max-w-7xl px-5 sm:px-8 flex flex-col sm:flex-row items-center justify-between gap-4 text-xs text-slate-500">
          <div className="flex items-center gap-2 font-display font-bold text-slate-800">
            <Clapperboard size={15} className="text-[#D97706]" />
            <span>SynapseCinema</span>
            <span className="font-sans font-normal text-slate-400">
              · Rạp phim trực tuyến &amp; Cộng đồng điện ảnh
            </span>
          </div>
          <div className="flex items-center gap-6 font-medium">
            <a href="#tuyen-tap" className="hover:text-slate-900">
              Tuyển tập
            </a>
            <a href="#trai-nghiem" className="hover:text-slate-900">
              Trải nghiệm
            </a>
            <a href="#hoi-dap" className="hover:text-slate-900">
              Giải đáp
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
