import {
  AlertTriangle,
  KeyRound,
  LayoutDashboard,
  Search,
  ShieldCheck,
  Sparkles,
  Terminal,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';

export type NavTab = 'live' | 'escalate' | 'health' | 'profile' | 'err404' | 'err403' | 'err500';

interface SidebarProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  pendingEscalations: number;
  dlqCount: number;
  isConnected: boolean;
  onTriggerMockBurst: () => void;
  collapsed?: boolean;
  sidebarStyle?: 'inset' | 'sidebar' | 'floating';
}

export default function Sidebar({
  activeTab,
  onSelectTab,
  pendingEscalations,
  dlqCount,
  isConnected,
  onTriggerMockBurst,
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
              Synapse AI
            </span>
          )}
        </div>

        {/* Search */}
        {!collapsed && (
          <div className="relative">
            <Search className="absolute left-2.5 top-2.5 text-muted-foreground" size={14} />
            <Input
              placeholder="Search..."
              className="h-8 pl-8 pr-10 text-xs bg-background border-border"
            />
            <kbd className="absolute right-2 top-1.5 text-[10px] font-mono px-1.5 py-0.5 rounded border border-border bg-muted text-muted-foreground">
              ⌘K
            </kbd>
          </div>
        )}

        {/* Dashboards Group */}
        <div className="space-y-1">
          {!collapsed && (
            <p className="px-3 text-[11px] font-medium text-muted-foreground uppercase tracking-wider mb-2">
              Dashboards
            </p>
          )}

          <button type="button" onClick={() => onSelectTab('live')} className={navBtnClass('live')} title="Overview">
            <span className="flex items-center gap-2.5">
              <LayoutDashboard size={16} /> {!collapsed && 'Overview'}
            </span>
            {!collapsed && (
              <Badge className="bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-0 text-[10px] px-1.5 py-0">
                {isConnected ? 'Live' : 'Off'}
              </Badge>
            )}
          </button>

          <button type="button" onClick={() => onSelectTab('escalate')} className={navBtnClass('escalate')} title="Escalation Queue">
            <span className="flex items-center gap-2.5">
              <AlertTriangle size={16} /> {!collapsed && 'Escalation Queue'}
            </span>
            {!collapsed && pendingEscalations > 0 && (
              <Badge variant="secondary" className="text-[10px] font-mono px-1.5 py-0">
                {pendingEscalations}
              </Badge>
            )}
          </button>

          <button type="button" onClick={() => onSelectTab('health')} className={navBtnClass('health')} title="System Health">
            <span className="flex items-center gap-2.5">
              <ShieldCheck size={16} /> {!collapsed && 'System Health (DLQ)'}
            </span>
            {!collapsed && dlqCount > 0 && (
              <Badge className="bg-rose-500/15 text-rose-600 dark:text-rose-400 border-0 text-[10px] font-mono px-1.5 py-0">
                {dlqCount}
              </Badge>
            )}
          </button>
        </div>

        {/* Workspace Group */}
        <div className="space-y-1">
          {!collapsed && (
            <p className="px-3 text-[11px] font-medium text-muted-foreground uppercase tracking-wider mb-2">
              Workspace
            </p>
          )}

          <button type="button" onClick={() => onSelectTab('profile')} className={navBtnClass('profile')} title="Settings & AI Keys">
            <span className="flex items-center gap-2.5">
              <KeyRound size={16} /> {!collapsed && 'Settings & AI Keys'}
            </span>
            {!collapsed && (
              <Badge className="bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-0 text-[10px] px-1.5 py-0">
                New
              </Badge>
            )}
          </button>

          <button
            type="button"
            onClick={onTriggerMockBurst}
            title="Pump 5 Mock Events"
            className={`w-full flex items-center ${collapsed ? 'justify-center px-2' : 'justify-between px-3'} py-2 rounded-lg text-sm font-medium text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100 transition-colors`}
          >
            <span className="flex items-center gap-2.5">
              <Terminal size={16} /> {!collapsed && 'Pump 5 Mock Events'}
            </span>
          </button>
        </div>
      </div>
    </aside>
  );
}
