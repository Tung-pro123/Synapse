import { useEffect, useState } from 'react';
import { Bell, LogOut, Moon, PanelLeft, Sun, User } from 'lucide-react';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Toaster } from '@/components/ui/sonner';
import { TooltipProvider } from '@/components/ui/tooltip';
import { useWebSocket } from './hooks/useWebSocket';
import { API_BASE_URL, DEFAULT_PREFERENCES, WS_URL, type AppPreferences, type DashboardStats, type UserProfile } from './types';
import AuthPage from './components/AuthPage';
import DateRangePicker, { type DateRange } from './components/DateRangePicker';
import ErrorPage, { DashboardErrorBoundary } from './components/ErrorPage';
import EscalationQueue from './components/EscalationQueue';
import ExportMenu, { type ExportRow } from './components/ExportMenu';
import LiveMetrics from './components/LiveMetrics';
import ProfileSettings from './components/ProfileSettings';
import Sidebar, { type NavTab } from './components/Sidebar';
import SystemHealth from './components/SystemHealth';

const TAB_TITLES: Record<NavTab, string> = {
  live: 'Dashboard',
  escalate: 'Escalation Queue',
  health: 'System Health',
  profile: 'Settings',
  err404: 'Error 404',
  err403: 'Error 403',
  err500: 'Error 500',
};

function getInitialTab(): NavTab {
  const path = window.location.pathname;
  if (path === '/' || path === '/dashboard') return 'live';
  if (path === '/escalations') return 'escalate';
  if (path === '/health') return 'health';
  if (path === '/profile') return 'profile';
  return 'err404';
}

export function App() {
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
  const [checkingAuth, setCheckingAuth] = useState<boolean>(() => !!localStorage.getItem('synapse_token'));
  const [pendingEscalations, setPendingEscalations] = useState(0);
  const [dlqCount, setDlqCount] = useState(0);
  const [dateRange, setDateRange] = useState<DateRange>(() => {
    const now = new Date();
    return {
      from: new Date(now.getFullYear(), now.getMonth(), now.getDate() - 27),
      to: new Date(now.getFullYear(), now.getMonth(), now.getDate()),
      label: 'Last 28 Days',
    };
  });
  const { isConnected, lastMessage } = useWebSocket(WS_URL);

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
          ? 'system-ui, sans-serif'
          : 'Inter, system-ui, sans-serif';
  }, [preferences]);

  useEffect(() => {
    if (!token) {
      setCheckingAuth(false);
      return;
    }
    const verifySession = async () => {
      try {
        const res = await fetch(`${API_BASE_URL}/api/auth/me`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (res.ok) {
          setUser(await res.json());
        } else {
          localStorage.removeItem('synapse_token');
          setToken(null);
          setUser(null);
        }
      } catch {
        localStorage.removeItem('synapse_token');
        setToken(null);
        setUser(null);
      } finally {
        setCheckingAuth(false);
      }
    };
    verifySession();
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
    setUser(null);
    toast.success('Đã đăng xuất');
  };

  const handlePumpMockBurst = async () => {
    const samples = [
      { text: 'Đơn #12345 giao chưa shop ơi?', action: 'reply', intent: 'order_inquiry', sentiment: 'neutral', reply_text: 'Dạ đơn #12345 đang trên đường giao ạ.' },
      { text: 'TÔI RẤT TỨC GIẬN, ĐÒI HOÀN TIỀN NGAY 😡', action: 'escalate', intent: 'complaint_refund', sentiment: 'negative', reply_text: '', guardrail_passed: false },
      { text: 'https://spam-link.xyz/promo', action: 'ignore', intent: 'spam', sentiment: 'neutral', reply_text: '' },
      { text: 'Đơn #99881 lỗi mạng thử lại', action: 'reply', intent: 'order_inquiry', sentiment: 'neutral', reply_text: 'Đang kiểm tra đơn #99881.', retry_count: 3, delivery_status: 'dlq', last_error: 'Timeout' },
      { text: 'Sản phẩm này bảo hành mấy tháng vậy shop?', action: 'reply', intent: 'policy_warranty', sentiment: 'neutral', reply_text: 'Dạ sản phẩm bảo hành 12 tháng chính hãng ạ.' },
    ];

    await Promise.all(
      samples.map((s) =>
        fetch(`${API_BASE_URL}/mock/event`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            channel: 'facebook_comment',
            confidence: 0.91,
            latency_ms: Math.floor(150 + Math.random() * 500),
            ...s,
          }),
        }),
      ),
    );
    toast.success('Đã bơm 5 sự kiện mẫu vào Dashboard!');
  };

  const goToDashboard = () => {
    window.history.pushState({}, '', '/');
    setActiveTab('live');
  };

  const fetchGlobalExportRows = async (): Promise<ExportRow[]> => {
    if (activeTab === 'escalate') {
      const res = await fetch(`${API_BASE_URL}/api/escalations?status=all`);
      return res.ok ? await res.json() : [];
    }
    if (activeTab === 'health') {
      const res = await fetch(`${API_BASE_URL}/api/delivery-logs?status=all`);
      return res.ok ? await res.json() : [];
    }
    const res = await fetch(`${API_BASE_URL}/api/messages?limit=200`);
    return res.ok ? await res.json() : [];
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
        <AuthPage
          onAuthenticated={(newToken, loggedInUser) => {
            setToken(newToken);
            setUser(loggedInUser);
          }}
        />
      </TooltipProvider>
    );
  }

  if (activeTab === 'err404' || activeTab === 'err500') {
    return (
      <TooltipProvider>
        <Toaster richColors position="bottom-right" />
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
            dlqCount={dlqCount}
            isConnected={isConnected}
            onTriggerMockBurst={handlePumpMockBurst}
            collapsed={sidebarCollapsed && preferences.collapsedSidebar === 'icons'}
            sidebarStyle={preferences.sidebarStyle}
          />
        )}

        <div className="flex-1 flex flex-col min-w-0">
          {/* Top Header Bar matching Shadcn UI Kit */}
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
                <span className="w-2.5 h-2.5 rounded-full bg-amber-500" />
                <span>Synapse Track 2</span>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <Badge
                variant="outline"
                className={`text-xs font-medium ${
                  isConnected
                    ? 'text-emerald-600 dark:text-emerald-400 border-emerald-500/30'
                    : 'text-rose-600 dark:text-rose-400 border-rose-500/30'
                }`}
              >
                <span
                  className={`w-1.5 h-1.5 rounded-full mr-1.5 ${
                    isConnected ? 'bg-emerald-500' : 'bg-rose-500 animate-pulse'
                  }`}
                />
                {isConnected ? 'WS Live' : 'Offline'}
              </Badge>

              <Button size="icon" variant="ghost" className="h-8 w-8" onClick={() => setActiveTab('escalate')}>
                <Bell size={16} />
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

          {/* Main Content Area */}
          <main
            className={`flex-1 p-6 w-full space-y-5 ${
              preferences.contentWidth === 'centered' ? 'max-w-[1280px] mx-auto' : 'max-w-full'
            }`}
          >
            {activeTab !== 'err403' && activeTab !== 'profile' && (
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h1 className="text-2xl font-bold tracking-tight">{TAB_TITLES[activeTab]}</h1>
                <div className="flex items-center gap-2">
                  <DateRangePicker value={dateRange} onChange={setDateRange} />
                  <ExportMenu
                    filenamePrefix={`synapse-${activeTab}-${dateRange.label.toLowerCase().replace(/\s+/g, '-')}`}
                    getRows={fetchGlobalExportRows}
                  />
                </div>
              </div>
            )}

            {activeTab === 'live' && (
              <LiveMetrics
                lastMessage={lastMessage}
                dateRange={dateRange}
                onNavigateTab={setActiveTab}
                onStatsChange={(s: DashboardStats) => {
                  setPendingEscalations(s.pending_escalations);
                  setDlqCount(s.dlq_count);
                }}
              />
            )}
            {activeTab === 'escalate' && (
              <EscalationQueue
                lastMessage={lastMessage}
                dateRange={dateRange}
                reviewerName={user?.username || 'Nhat_CSKH'}
              />
            )}
            {activeTab === 'health' && (
              <SystemHealth lastMessage={lastMessage} dateRange={dateRange} />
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
            {activeTab === 'err403' && (
              <ErrorPage
                code={403}
                onGoBack={() => setActiveTab('live')}
                onGoDashboard={goToDashboard}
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
