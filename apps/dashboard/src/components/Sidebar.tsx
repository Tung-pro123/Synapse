import {
  AlertTriangle,
  FlaskConical,
  LayoutDashboard,
  MessageSquare,
  ScrollText,
  Sparkles,
  Tags,
  TrendingUp,
} from 'lucide-react';

export type NavTab = 'live' | 'trends' | 'comment-labels' | 'conversations' | 'escalate' | 'logs' | 'demo' | 'profile' | 'err404' | 'err500';

interface SidebarProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  pendingEscalations: number;
  isConnected: boolean;
  collapsed?: boolean;
  sidebarStyle?: 'inset' | 'sidebar' | 'floating';
}

export default function Sidebar({
  activeTab,
  onSelectTab,
  pendingEscalations,
  isConnected,
  collapsed = false,
  sidebarStyle = 'sidebar',
}: SidebarProps) {
  const navBtnClass = (tab: NavTab) =>
    `w-full flex items-center ${collapsed ? 'justify-center px-2' : 'justify-between px-3'} py-2 rounded-lg text-sm font-medium transition-colors ${
      activeTab === tab
        ? 'bg-zinc-200/80 text-zinc-950 dark:bg-zinc-800 dark:text-zinc-50'
        : 'text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100'
    }`;

  const containerStyle =
    sidebarStyle === 'floating'
      ? 'm-3 rounded-xl border border-border shadow-md min-h-[calc(100vh-1.5rem)]'
      : sidebarStyle === 'inset'
        ? 'border-r border-border bg-muted/30 min-h-screen'
        : 'border-r border-border bg-zinc-50/70 dark:bg-zinc-950 min-h-screen';

  return (
    <aside
      className={`${collapsed ? 'w-16' : 'w-64'} shrink-0 flex flex-col transition-all duration-200 ${containerStyle}`}
    >
      <div className={`${collapsed ? 'p-2.5' : 'p-4'} space-y-5`}>
        {/* Brand */}
        <div className={`flex items-center ${collapsed ? 'justify-center' : 'gap-2.5 px-1'}`}>
          <div className="w-7 h-7 rounded-md bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 flex items-center justify-center shrink-0">
            <Sparkles size={15} />
          </div>
          {!collapsed && (
            <span className="font-semibold text-sm tracking-tight text-foreground">
              LumaPlay AI
            </span>
          )}
        </div>

        {/* 5 Core LumaPlay Tabs */}
        <div className="space-y-1">
          {!collapsed && (
            <p className="px-3 text-[11px] font-medium text-muted-foreground uppercase tracking-wider mb-2">
              Quản trị hệ thống
            </p>
          )}

          <button type="button" onClick={() => onSelectTab('live')} className={navBtnClass('live')} title="Giám sát trực tiếp">
            <span className="flex items-center gap-2.5">
              <LayoutDashboard size={16} /> {!collapsed && 'Giám sát trực tiếp'}
            </span>
            {!collapsed && (
              <span
                className={`w-2 h-2 rounded-full ${
                  isConnected ? 'bg-emerald-500' : 'bg-rose-500'
                }`}
              />
            )}
          </button>

          <button type="button" onClick={() => onSelectTab('trends')} className={navBtnClass('trends')} title="Xu hướng Phim">
            <span className="flex items-center gap-2.5">
              <TrendingUp size={16} /> {!collapsed && 'Xu hướng Phim'}
            </span>
          </button>

          <button type="button" onClick={() => onSelectTab('comment-labels')} className={navBtnClass('comment-labels')} title="Nhãn bình luận" aria-current={activeTab === 'comment-labels' ? 'page' : undefined}>
            <span className="flex items-center gap-2.5">
              <Tags size={16} /> {!collapsed && 'Nhãn bình luận'}
            </span>
          </button>

          <button type="button" onClick={() => onSelectTab('conversations')} className={navBtnClass('conversations')} title="Hội thoại">
            <span className="flex items-center gap-2.5">
              <MessageSquare size={16} /> {!collapsed && 'Hội thoại'}
            </span>
          </button>

          <button type="button" onClick={() => onSelectTab('escalate')} className={navBtnClass('escalate')} title="Hàng đợi hỗ trợ">
            <span className="flex items-center gap-2.5">
              <AlertTriangle size={16} /> {!collapsed && 'Hàng đợi hỗ trợ'}
            </span>
            {!collapsed && pendingEscalations > 0 && (
              <span className="text-xs font-mono text-amber-600 dark:text-amber-400 font-semibold">
                {pendingEscalations}
              </span>
            )}
          </button>

          <button type="button" onClick={() => onSelectTab('logs')} className={navBtnClass('logs')} title="Nhật ký luồng & Dữ liệu">
            <span className="flex items-center gap-2.5">
              <ScrollText size={16} /> {!collapsed && 'Nhật ký luồng'}
            </span>
          </button>

          <button type="button" onClick={() => onSelectTab('demo')} className={navBtnClass('demo')} title="Kiểm thử & Đánh giá">
            <span className="flex items-center gap-2.5">
              <FlaskConical size={16} /> {!collapsed && 'Kiểm thử & Đánh giá'}
            </span>
          </button>
        </div>
      </div>
    </aside>
  );
}
