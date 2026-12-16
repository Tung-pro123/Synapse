import { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import { Bell, LogOut, Moon, PanelLeft, Sun, User } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Toaster } from '@/components/ui/sonner';
import { TooltipProvider } from '@/components/ui/tooltip';
import { useWebSocket } from './hooks/useWebSocket';
import { API_BASE_URL, DEFAULT_PREFERENCES, WS_URL, type AppPreferences, type DashboardStats, type UserProfile } from './types';
import AuthPage from './components/AuthPage';
import LandingPage from './components/LandingPage';
import { apiFetch } from './lib/api';
import DateRangePicker, { type DateRange } from './components/DateRangePicker';
import ErrorPage, { DashboardErrorBoundary } from './components/ErrorPage';
import Sidebar, { type NavTab } from './components/Sidebar';

const FilmPage = lazy(() => import('./components/FilmPage'));
const LiveRoomPage = lazy(() => import('./components/LiveRoomPage'));
const ConversationsView = lazy(() => import('./components/ConversationsView'));
const DemoEvaluation = lazy(() => import('./components/DemoEvaluation'));
const EscalationQueue = lazy(() => import('./components/EscalationQueue'));
const LiveMetrics = lazy(() => import('./components/LiveMetrics'));
const ProfileSettings = lazy(() => import('./components/ProfileSettings'));
const TrendsAnalytics = lazy(() => import('./components/TrendsAnalytics'));
const CommentLabels = lazy(() => import('./components/CommentLabels'));
const WssIdempotencyLogs = lazy(() => import('./components/WssIdempotencyLogs'));

const TAB_TITLES: Record<NavTab, string> = {
  live: 'Giám sát trực tiếp',
  trends: 'Xu hướng Phim & Cảm xúc',
  'comment-labels': 'Nhãn bình luận',
  conversations: 'Hội thoại khán giả',
  escalate: 'Hàng đợi hỗ trợ',
  logs: 'Nhật ký luồng & Dữ liệu',
  demo: 'Kiểm thử & Đánh giá',
  profile: 'Cài đặt',
  err404: 'Error 404',
  err500: 'Error 500',
};

function getInitialPublicView(): 'landing' | 'login' | 'register' {
  const path = window.location.pathname.replace(/\/$/, '') || '/';
  if (path === '/login') return 'login';
  if (path === '/register') return 'register';
  return 'landing';
}

function getInitialTab(): NavTab {
  const path = window.location.pathname;
  if (path === '/' || path === '/dashboard' || path === '/login' || path === '/register') return 'live';
  if (path === '/trends') return 'trends';
  if (path === '/comment-labels') return 'comment-labels';
  if (path === '/conversations') return 'conversations';
  if (path === '/escalations') return 'escalate';
  if (path === '/logs') return 'logs';
  if (path === '/demo') return 'demo';
  if (path === '/profile') return 'profile';
  return 'err404';
}

export function App() {
  return <Suspense fallback={<p role="status" className="p-6 text-sm">Đang tải…</p>}><SynapseApp /></Suspense>;
}

function SynapseApp() {
  const [activeTab, setActiveTab] = useState<NavTab>(getInitialTab);
  const [preferences, setPreferences] = useState<AppPreferences>(() => {
    try {
      const saved = localStorage.getItem('synapse_preferences');
      return saved ? { ...DEFAULT_PREFERENCES, ...JSON.parse(saved) } : DEFAULT_PREFERENCES;
    } catch {
      return DEFAULT_PREFERENCES;
    }
  });
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [token, setToken] = useState<string | null>(() => localStorage.getItem('synapse_token'));
  const [user, setUser] = useState<UserProfile | null>(null);
  const [verifiedForToken, setVerifiedForToken] = useState<string | null>(null);
  const checkingAuth = Boolean(token && verifiedForToken !== token);
  const [viewerRoute, setViewerRoute] = useState<'phim' | 'live'>(() =>
    window.location.pathname.replace(/\/$/, '') === '/live' ? 'live' : 'phim',
  );
  const [publicView, setPublicView] = useState<'landing' | 'login' | 'register'>(getInitialPublicView);
  const [pendingEscalations, setPendingEscalations] = useState(0);
  const updatePending = useCallback((stats: DashboardStats) => {
    setPendingEscalations(stats.pending_escalations);
  }, []);
  const [dateRange, setDateRange] = useState<DateRange | null>(null);
  const isOperator = user?.role === 'admin' || user?.role === 'operator';
  const { isConnected, inbox } = useWebSocket(WS_URL, isOperator && token ? token : null);

  useEffect(() => {
    const syncPublicPath = () => {
      setPublicView(getInitialPublicView());
      const clean = window.location.pathname.replace(/\/$/, '');
      if (clean === '/live') setViewerRoute('live');
      else if (clean === '/phim') setViewerRoute('phim');
    };
    window.addEventListener('popstate', syncPublicPath);
    return () => window.removeEventListener('popstate', syncPublicPath);
  }, []);

  useEffect(() => {
    if (user?.role === 'viewer') {
      const clean = window.location.pathname.replace(/\/$/, '');
      if (clean !== '/phim' && clean !== '/live') {
        window.history.replaceState({}, '', '/phim');
      }
    } else if ((user?.role === 'admin' || user?.role === 'operator') && (window.location.pathname === '/login' || window.location.pathname === '/register')) {
      window.history.replaceState({}, '', '/');
    }
  }, [user]);

  useEffect(() => {
    if (!isOperator) return;
    const params = new URLSearchParams();
    if (dateRange) {
      const start = new Date(dateRange.from.getFullYear(), dateRange.from.getMonth(), dateRange.from.getDate());
      const end = new Date(dateRange.to.getFullYear(), dateRange.to.getMonth(), dateRange.to.getDate(), 23, 59, 59, 999);
      params.set('start_date', start.toISOString());
      params.set('end_date', end.toISOString());
    }
    const qs = params.toString();
    let cancelled = false;
    apiFetch(`${API_BASE_URL}/api/stats${qs ? `?${qs}` : ''}`)
      .then((res) => (res.ok ? res.json() : null))
      .then((stats: DashboardStats | null) => {
        if (!cancelled && stats) setPendingEscalations(stats.pending_escalations || 0);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [dateRange, isOperator]);

  useEffect(() => {
    localStorage.setItem('synapse_preferences', JSON.stringify(preferences));
    const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    const isDark =
      preferences.theme === 'dark' || (preferences.theme === 'system' && prefersDark);
    document.documentElement.classList.toggle('dark', isDark);

    document.documentElement.style.fontSize =
      preferences.interfaceSize === 'compact'
        ? '14px'
        : preferences.interfaceSize === 'large'
          ? '18px'
          : '16px';

    document.body.style.fontFamily =
      preferences.font === 'mono'
        ? '"JetBrains Mono", monospace'
        : preferences.font === 'inter'
          ? '"Plus Jakarta Sans", "Be Vietnam Pro", system-ui, sans-serif'
          : '"Be Vietnam Pro", "Plus Jakarta Sans", system-ui, sans-serif';
  }, [preferences]);

  useEffect(() => {
    if (!token) return;
    let disposed = false;
    const verifySession = async () => {
      try {
        const res = await fetch(`${API_BASE_URL}/api/auth/me`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (disposed) return;
        if (res.ok) {
          setUser(await res.json());
        } else {
          localStorage.removeItem('synapse_token');
          setToken(null);
          setUser(null);
        }
      } catch {
        if (!disposed) {
          localStorage.removeItem('synapse_token');
          setToken(null);
          setUser(null);
        }
      } finally {
        if (!disposed) setVerifiedForToken(token);
      }
    };
    void verifySession();
    return () => {
      disposed = true;
    };
  }, [token]);

  const handleLogout = async () => {
    if (token) {
      await fetch(`${API_BASE_URL}/api/auth/logout`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      }).catch(() => {});
    }
    localStorage.removeItem('synapse_token');
    setToken(null);
    setVerifiedForToken(null);
    setUser(null);
    setPublicView('landing');
    setActiveTab('live');
    window.history.pushState({}, '', '/');
    toast.success('Đã đăng xuất');
  };

  const navigatePublic = (target: 'landing' | 'login' | 'register') => {
    const path = target === 'landing' ? '/' : `/${target}`;
    window.history.pushState({}, '', path);
    setPublicView(target);
    window.scrollTo(0, 0);
  };

  const goToDashboard = () => {
    window.history.pushState({}, '', '/');
    setActiveTab('live');
  };

  if (checkingAuth) {
    return (
      <div className="min-h-screen bg-background text-muted-foreground flex items-center justify-center text-sm">
        Đang kiểm tra phiên đăng nhập...
      </div>
    );
  }

  if (!token || !user) {
    return (
      <TooltipProvider>
        <Toaster richColors position="top-center" />
        {publicView === 'landing' ? (
          <LandingPage onNavigateAuth={(mode) => navigatePublic(mode)} />
        ) : (
          <AuthPage
            key={publicView}
            initialMode={publicView}
            onCancel={() => navigatePublic('landing')}
            onAuthenticated={(newToken, loggedInUser) => {
              setVerifiedForToken(newToken);
              setToken(newToken);
              setUser(loggedInUser);
            }}
          />
        )}
      </TooltipProvider>
    );
  }

  const openLiveRoom = (filmId?: string) => {
    const qs = filmId ? `?film=${encodeURIComponent(filmId)}` : '';
    window.history.pushState({}, '', `/live${qs}`);
    setViewerRoute('live');
  };

  const openFilmCatalog = () => {
    window.history.pushState({}, '', '/phim');
    setViewerRoute('phim');
  };

  const cleanPath = window.location.pathname.replace(/\/$/, '');
  if (!isOperator || cleanPath === '/phim' || cleanPath === '/live') {
    if (viewerRoute === 'live' || cleanPath === '/live') {
      return (
        <TooltipProvider>
          <Toaster richColors position="top-center" />
          <LiveRoomPage
            token={token}
            user={user}
            canManage={isOperator}
            onBackToCatalog={openFilmCatalog}
            onGoDashboard={isOperator ? goToDashboard : undefined}
            onLogout={handleLogout}
          />
        </TooltipProvider>
      );
    }
    return (
      <TooltipProvider>
        <Toaster richColors position="top-center" />
        <FilmPage
          onLogout={handleLogout}
          canManage={isOperator}
          viewerId={user.id}
          user={user}
          onUserUpdated={setUser}
          onOpenLiveRoom={openLiveRoom}
        />
      </TooltipProvider>
    );
  }

  if (activeTab === 'err404' || activeTab === 'err500') {
    return (
      <TooltipProvider>
        <Toaster richColors position="top-center" />
        <div className="min-h-screen bg-background flex items-center justify-center">
          <ErrorPage
            code={activeTab === 'err404' ? 404 : 500}
            onGoBack={() => setActiveTab('live')}
            onGoDashboard={goToDashboard}
            onRetry={goToDashboard}
          />
        </div>
      </TooltipProvider>
    );
  }

  const isDarkActive =
    preferences.theme === 'dark' ||
    (preferences.theme === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);

  const showSidebar = !(sidebarCollapsed && preferences.collapsedSidebar === 'hidden');

  return (
    <DashboardErrorBoundary onGoDashboard={goToDashboard}>
    <TooltipProvider>
      <Toaster richColors position="top-center" />
      <div className="min-h-screen bg-background text-foreground flex">
        {showSidebar && (
          <Sidebar
            activeTab={activeTab}
            onSelectTab={setActiveTab}
            pendingEscalations={pendingEscalations}
            isConnected={isConnected}
            collapsed={sidebarCollapsed && preferences.collapsedSidebar === 'icons'}
            sidebarStyle={preferences.sidebarStyle}
          />
        )}

        <div className="flex-1 flex flex-col min-w-0">
          <header className="h-14 border-b border-border bg-background/95 backdrop-blur px-6 flex items-center justify-between sticky top-0 z-20">
            <div className="flex items-center gap-3">
              <Button
                size="icon"
                variant="ghost"
                className="h-8 w-8"
                onClick={() => setSidebarCollapsed((v) => !v)}
              >
                <PanelLeft size={16} />
              </Button>
              <div className="h-4 w-px bg-border" />
              <div className="flex items-center gap-2 text-sm font-medium">
                <span className="w-2.5 h-2.5 rounded-full bg-emerald-500" />
                <span>LumaPlay Track 2</span>
                <a className="underline underline-offset-4" href="/phim">Trang phim</a>
                <a className="underline underline-offset-4 text-amber-600 dark:text-amber-400" href="/live">Phòng Live</a>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <span
                className={`inline-flex items-center gap-1.5 text-xs font-medium px-2 ${
                  isConnected
                    ? 'text-emerald-600 dark:text-emerald-400'
                    : 'text-rose-600 dark:text-rose-400'
                }`}
              >
                <span
                  className={`w-1.5 h-1.5 rounded-full ${
                    isConnected ? 'bg-emerald-500' : 'bg-rose-500 animate-pulse'
                  }`}
                />
                {isConnected ? 'Trực tuyến' : 'Mất kết nối'}
              </span>

              <Button
                size="sm"
                variant="ghost"
                className="h-8 px-2 gap-1.5"
                onClick={() => setActiveTab('escalate')}
                title="Hàng đợi hỗ trợ"
              >
                <Bell size={16} />
                {pendingEscalations > 0 && (
                  <span className="text-xs font-mono font-semibold text-amber-600 dark:text-amber-400">
                    {pendingEscalations}
                  </span>
                )}
              </Button>

              <Button
                size="icon"
                variant="ghost"
                className="h-8 w-8"
                onClick={() =>
                  setPreferences((p) => ({
                    ...p,
                    theme: isDarkActive ? 'light' : 'dark',
                  }))
                }
                title="Đổi Light / Dark Mode"
              >
                {isDarkActive ? <Sun size={16} /> : <Moon size={16} />}
              </Button>

              <div className="flex items-center gap-2 pl-1">
                <Button
                  size="sm"
                  variant="outline"
                  className="h-8 text-xs gap-1.5"
                  onClick={() => setActiveTab('profile')}
                >
                  <User size={14} /> @{user.username}
                </Button>
                <Button size="icon" variant="ghost" className="h-8 w-8" onClick={handleLogout} title="Đăng xuất">
                  <LogOut size={15} />
                </Button>
              </div>
            </div>
          </header>

          <main
            className={`flex-1 p-6 w-full space-y-5 ${
              preferences.contentWidth === 'centered' ? 'max-w-[1280px] mx-auto' : 'max-w-full'
            }`}
          >
            {activeTab !== 'profile' && (
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h1 className="text-2xl font-bold tracking-tight">{TAB_TITLES[activeTab]}</h1>
                {(activeTab === 'live' || activeTab === 'escalate' || activeTab === 'trends') && (
                  <DateRangePicker value={dateRange} onChange={setDateRange} />
                )}
              </div>
            )}

            {activeTab === 'live' && (
              <LiveMetrics
                inbox={inbox}
                dateRange={dateRange}
                onNavigateTab={setActiveTab}
                onStatsChange={updatePending}
              />
            )}
            {activeTab === 'trends' && (
              <TrendsAnalytics inbox={inbox} dateRange={dateRange} />
            )}
            {activeTab === 'comment-labels' && <CommentLabels />}
            {activeTab === 'conversations' && (
              <ConversationsView inbox={inbox} />
            )}
            {activeTab === 'escalate' && (
              <EscalationQueue
                inbox={inbox}
                dateRange={dateRange}
                reviewerName={user.username}
              />
            )}
            {activeTab === 'logs' && <WssIdempotencyLogs inbox={inbox} />}
            {activeTab === 'demo' && (
              <DemoEvaluation onOpenConversations={() => setActiveTab('conversations')} />
            )}
            {activeTab === 'profile' && (
              <ProfileSettings
                token={token}
                user={user}
                preferences={preferences}
                onUpdatePreferences={setPreferences}
                onOpenAuth={() => {}}
                onUserUpdated={(updated) => setUser(updated)}
                onLoggedOut={() => {
                  localStorage.removeItem('synapse_token');
                  setToken(null);
                  setUser(null);
                }}
              />
            )}
          </main>
        </div>
      </div>
    </TooltipProvider>
    </DashboardErrorBoundary>
  );
}

export default App;
