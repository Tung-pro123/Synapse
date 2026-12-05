import { useEffect, useState, type FormEvent } from 'react';
import {
  Bell,
  Cpu,
  KeyRound,
  Lock,
  LogOut,
  Monitor,
  Palette,
  Plus,
  RefreshCw,
  Save,
  Server,
  Shield,
  Trash2,
  User,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Separator } from '@/components/ui/separator';
import { Textarea } from '@/components/ui/textarea';
import {
  API_BASE_URL,
  DEFAULT_PREFERENCES,
  type AIConfigState,
  type AIProvider,
  type AppPreferences,
  type UserProfile,
} from '../types';

interface ProfileSettingsProps {
  token: string | null;
  user: UserProfile | null;
  preferences: AppPreferences;
  onUpdatePreferences: (next: AppPreferences) => void;
  onOpenAuth: () => void;
  onUserUpdated: (user: UserProfile) => void;
  onLoggedOut: () => void;
}

type SettingsSection = 'profile' | 'account' | 'appearance' | 'notifications' | 'display' | 'ai';

interface SessionItem {
  session_id: string;
  user_agent: string;
  expires_at: string;
  created_at: string;
}

const PROVIDERS: { value: AIProvider; label: string; defaultModel: string }[] = [
  { value: 'openai', label: 'OpenAI (GPT-4o-mini)', defaultModel: 'gpt-4o-mini' },
  { value: 'deepseek', label: 'DeepSeek API', defaultModel: 'deepseek-chat' },
  { value: 'openrouter', label: 'OpenRouter (Jev / Multi-model)', defaultModel: 'openai/gpt-4o-mini' },
  { value: 'ollama_local', label: 'AI Local (Ollama / LM Studio)', defaultModel: 'qwen2.5:7b' },
];

export default function ProfileSettings({
  token,
  user,
  preferences,
  onUpdatePreferences,
  onOpenAuth,
  onUserUpdated,
  onLoggedOut,
}: ProfileSettingsProps) {
  const [section, setSection] = useState<SettingsSection>('profile');
  const [draftPrefs, setDraftPrefs] = useState<AppPreferences>(preferences);

  // Profile state
  const [email, setEmail] = useState(user?.email ?? '');
  const [bio, setBio] = useState(user?.bio ?? '');
  const [links, setLinks] = useState<string[]>(
    user?.links && user.links.length > 0 ? user.links : ['https://synapse.ai'],
  );
  const [savingProfile, setSavingProfile] = useState(false);

  // Account / Security state
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [sessions, setSessions] = useState<SessionItem[]>([]);

  // AI Keys & Local AI state
  const [config, setConfig] = useState<AIConfigState | null>(null);
  const [provider, setProvider] = useState<AIProvider>('openai');
  const [modelName, setModelName] = useState('gpt-4o-mini');
  const [localEndpoint, setLocalEndpoint] = useState('http://localhost:11434');
  const [newKeyInput, setNewKeyInput] = useState('');
  const [rawKeysToSave, setRawKeysToSave] = useState<string[] | null>(null);
  const [localTestResult, setLocalTestResult] = useState<{ connected: boolean; detail: string } | null>(null);
  const [savingAI, setSavingAI] = useState(false);

  const authHeaders = token
    ? {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      }
    : null;

  useEffect(() => {
    setDraftPrefs(preferences);
  }, [preferences]);

  useEffect(() => {
    if (user) {
      setEmail(user.email || '');
      setBio(user.bio || '');
      setLinks(user.links && user.links.length > 0 ? user.links : ['https://synapse.ai']);
    }
  }, [user]);

  useEffect(() => {
    if (!authHeaders) return;
    const loadSettingsData = async () => {
      try {
        const [aiRes, sessRes] = await Promise.all([
          fetch(`${API_BASE_URL}/api/profile/ai-config`, { headers: authHeaders }),
          fetch(`${API_BASE_URL}/api/auth/sessions`, { headers: authHeaders }),
        ]);
        if (aiRes.ok) {
          const data: AIConfigState = await aiRes.json();
          setConfig(data);
          setProvider(data.provider);
          setModelName(data.model_name);
          setLocalEndpoint(data.local_endpoint);
        }
        if (sessRes.ok) setSessions(await sessRes.json());
      } catch {
        // Silent fallback when offline
      }
    };
    loadSettingsData();
  }, [token]);

  const applyAndSavePrefs = (label: string, partial?: Partial<AppPreferences>) => {
    const merged = { ...draftPrefs, ...partial };
    setDraftPrefs(merged);
    onUpdatePreferences(merged);
    toast.success(label);
  };

  const resetPrefs = () => {
    setDraftPrefs(DEFAULT_PREFERENCES);
    onUpdatePreferences(DEFAULT_PREFERENCES);
    toast.info('Đã khôi phục mặc định');
  };

  const handleSaveProfile = async () => {
    if (!authHeaders) return;
    setSavingProfile(true);
    try {
      const res = await fetch(`${API_BASE_URL}/api/profile`, {
        method: 'PUT',
        headers: authHeaders,
        body: JSON.stringify({ email, bio, links }),
      });
      if (res.ok) {
        onUserUpdated(await res.json());
        toast.success('Profile settings updated');
      } else {
        toast.error('Cập nhật Profile thất bại');
      }
    } finally {
      setSavingProfile(false);
    }
  };

  const handleChangePassword = async (e: FormEvent) => {
    e.preventDefault();
    if (!authHeaders) return;
    if (newPassword !== confirmPassword) {
      toast.error('Mật khẩu xác nhận không khớp');
      return;
    }
    const res = await fetch(`${API_BASE_URL}/api/auth/change-password`, {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    const data = await res.json();
    if (res.ok) {
      toast.success('Password updated! Vui lòng đăng nhập lại.');
      onLoggedOut();
    } else {
      toast.error(data.detail || 'Không thể đổi mật khẩu');
    }
  };

  const handleLogoutAll = async () => {
    if (!authHeaders) return;
    await fetch(`${API_BASE_URL}/api/auth/logout-all`, { method: 'POST', headers: authHeaders });
    toast.success('Đã thu hồi toàn bộ phiên đăng nhập');
    onLoggedOut();
  };

  const handleSaveAIConfig = async (overrideKeys?: string[]) => {
    if (!authHeaders) return;
    setSavingAI(true);
    try {
      const res = await fetch(`${API_BASE_URL}/api/profile/ai-config`, {
        method: 'PUT',
        headers: authHeaders,
        body: JSON.stringify({
          provider,
          model_name: modelName,
          local_endpoint: localEndpoint,
          api_keys: overrideKeys ?? rawKeysToSave ?? undefined,
        }),
      });
      if (res.ok) {
        setConfig(await res.json());
        setRawKeysToSave(null);
        toast.success('AI Engine config saved');
      } else {
        toast.error('Lưu cấu hình AI thất bại');
      }
    } finally {
      setSavingAI(false);
    }
  };

  const handleAddKey = async () => {
    const trimmed = newKeyInput.trim();
    if (!trimmed) return;
    const nextKeys = [...(rawKeysToSave ?? []), trimmed];
    setRawKeysToSave(nextKeys);
    setNewKeyInput('');
    await handleSaveAIConfig(nextKeys);
  };

  const handleRotateKey = async () => {
    if (!authHeaders) return;
    const res = await fetch(`${API_BASE_URL}/api/profile/ai-config/rotate-key`, {
      method: 'POST',
      headers: authHeaders,
    });
    const data = await res.json();
    if (res.ok) {
      setConfig(data);
      toast.success(`Đã xoay sang key #${data.active_key_index + 1}: ${data.active_key_masked}`);
    } else {
      toast.error(data.detail || 'Không thể xoay key');
    }
  };

  const handleTestLocal = async () => {
    if (!authHeaders) return;
    await handleSaveAIConfig();
    const res = await fetch(`${API_BASE_URL}/api/profile/ai-config/test-local`, {
      method: 'POST',
      headers: authHeaders,
    });
    const data = await res.json();
    setLocalTestResult({ connected: data.connected, detail: data.detail });
    if (data.connected) toast.success(data.detail);
    else toast.error(data.detail);
  };

  const subNavBtn = (id: SettingsSection) =>
    `w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
      section === id
        ? 'bg-muted text-foreground'
        : 'text-muted-foreground hover:bg-muted/50 hover:text-foreground'
    }`;

  const renderAuthGate = (title: string) => (
    <Card className="border-border shadow-sm max-w-lg">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <Lock size={18} /> {title}
        </CardTitle>
        <CardDescription>
          Đăng nhập hoặc tạo tài khoản chuẩn OWASP để chỉnh sửa và lưu thông tin này lên server.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Button onClick={onOpenAuth}>Đăng nhập / Đăng ký ngay</Button>
      </CardContent>
    </Card>
  );

  const ToggleSwitch = ({
    checked,
    onChange,
  }: {
    checked: boolean;
    onChange: (val: boolean) => void;
  }) => (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors ${
        checked ? 'bg-primary' : 'bg-zinc-300 dark:bg-zinc-700'
      }`}
    >
      <span
        className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-background shadow-sm transition ${
          checked ? 'translate-x-4' : 'translate-x-0'
        }`}
      />
    </button>
  );

  return (
    <div className="max-w-4xl mx-auto space-y-6 py-2">
      <div>
        <h2 className="text-xl font-semibold tracking-tight">Settings</h2>
        <p className="text-sm text-muted-foreground">
          Manage your profile, account, appearance, notifications, display, and AI key preferences.
        </p>
      </div>

      <div className="flex flex-col md:flex-row gap-8 items-start">
        {/* Left Settings Sub-navigation matching screenshots */}
        <nav className="w-full md:w-52 shrink-0 space-y-1">
          <button type="button" onClick={() => setSection('profile')} className={subNavBtn('profile')}>
            <User size={16} /> Profile
          </button>
          <button type="button" onClick={() => setSection('account')} className={subNavBtn('account')}>
            <Shield size={16} /> Account
          </button>
          <button type="button" onClick={() => setSection('appearance')} className={subNavBtn('appearance')}>
            <Palette size={16} /> Appearance
          </button>
          <button type="button" onClick={() => setSection('notifications')} className={subNavBtn('notifications')}>
            <Bell size={16} /> Notifications
          </button>
          <button type="button" onClick={() => setSection('display')} className={subNavBtn('display')}>
            <Monitor size={16} /> Display
          </button>
          <Separator className="my-2" />
          <button type="button" onClick={() => setSection('ai')} className={subNavBtn('ai')}>
            <KeyRound size={16} /> AI Keys &amp; Local
          </button>
        </nav>

        {/* Right Main Settings Area */}
        <div className="flex-1 w-full max-w-3xl space-y-5">
          {section === 'profile' &&
            (!token || !user ? (
              renderAuthGate('Profile Settings')
            ) : (
              <Card className="border-border shadow-sm">
                <CardHeader className="border-b border-border pb-4">
                  <CardTitle className="text-base">Profile</CardTitle>
                  <CardDescription>This is how other people see you across the dashboard.</CardDescription>
                </CardHeader>

                <CardContent className="divide-y divide-border p-0">
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                    <div>
                      <Label className="text-sm font-medium">Avatar</Label>
                      <p className="text-xs text-muted-foreground mt-0.5">PNG, JPG or GIF, up to 2 MB.</p>
                    </div>
                    <div className="sm:col-span-2 flex items-center gap-3">
                      <div className="w-11 h-11 rounded-full bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 flex items-center justify-center font-semibold text-sm">
                        {user.username.slice(0, 2).toUpperCase()}
                      </div>
                      <Button type="button" variant="outline" size="sm" onClick={() => toast.info('Avatar tự động dùng 2 ký tự đầu tên tài khoản.')}>
                        Change
                      </Button>
                      <Button type="button" variant="ghost" size="sm" className="text-muted-foreground">
                        Remove
                      </Button>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-start">
                    <div>
                      <Label className="text-sm font-medium">Username</Label>
                      <p className="text-xs text-muted-foreground mt-0.5">Your public handle. It appears in audit logs.</p>
                    </div>
                    <div className="sm:col-span-2">
                      <div className="flex items-center h-9 rounded-md border border-input bg-muted/30 px-3 text-sm">
                        <span className="text-muted-foreground mr-1">synapse.ai/</span>
                        <span className="font-medium text-foreground">{user.username}</span>
                      </div>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-start">
                    <div>
                      <Label htmlFor="profile-email" className="text-sm font-medium">Public email</Label>
                      <p className="text-xs text-muted-foreground mt-0.5">Only verified addresses can be shown.</p>
                    </div>
                    <div className="sm:col-span-2">
                      <Input id="profile-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} className="h-9" />
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-start">
                    <div>
                      <Label htmlFor="profile-bio" className="text-sm font-medium">Bio</Label>
                      <p className="text-xs text-muted-foreground mt-0.5">A short introduction shown on your profile card.</p>
                    </div>
                    <div className="sm:col-span-2 space-y-1">
                      <Textarea
                        id="profile-bio"
                        value={bio}
                        onChange={(e) => setBio(e.target.value.slice(0, 160))}
                        rows={3}
                      />
                      <p className="text-right text-[11px] text-muted-foreground font-mono">{bio.length}/160</p>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-start">
                    <div>
                      <Label className="text-sm font-medium">Links</Label>
                      <p className="text-xs text-muted-foreground mt-0.5">Your website, blog or social profiles. Up to 5 links.</p>
                    </div>
                    <div className="sm:col-span-2 space-y-2">
                      {links.map((link, idx) => (
                        <div key={idx} className="flex items-center gap-2">
                          <Input
                            value={link}
                            onChange={(e) => {
                              const copy = [...links];
                              copy[idx] = e.target.value;
                              setLinks(copy);
                            }}
                            className="h-9 text-sm"
                          />
                          <Button type="button" variant="ghost" size="icon-sm" onClick={() => setLinks(links.filter((_, i) => i !== idx))}>
                            <X size={14} />
                          </Button>
                        </div>
                      ))}
                      {links.length < 5 && (
                        <Button type="button" variant="outline" size="sm" onClick={() => setLinks([...links, ''])}>
                          <Plus size={14} className="mr-1" /> Add link
                        </Button>
                      )}
                    </div>
                  </div>
                </CardContent>

                <CardFooter className="justify-between bg-muted/20">
                  <p className="text-xs text-muted-foreground">Your username can be changed once every 30 days.</p>
                  <div className="flex items-center gap-2">
                    <Button type="button" variant="ghost" size="sm" onClick={() => setBio(user.bio || '')}>
                      Reset
                    </Button>
                    <Button type="button" size="sm" onClick={handleSaveProfile} disabled={savingProfile}>
                      {savingProfile ? 'Saving...' : 'Save changes'}
                    </Button>
                  </div>
                </CardFooter>
              </Card>
            ))}

          {section === 'account' &&
            (!token || !user ? (
              renderAuthGate('Account & OWASP Security')
            ) : (
              <>
                <Card className="border-border shadow-sm">
                  <CardHeader className="border-b border-border pb-4">
                    <CardTitle className="text-base">Account</CardTitle>
                    <CardDescription>Personal details used in audit logs and notifications.</CardDescription>
                  </CardHeader>
                  <CardContent className="divide-y divide-border p-0">
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                      <div>
                        <Label className="text-sm font-medium">Full name</Label>
                        <p className="text-xs text-muted-foreground mt-0.5">Shown on your profile and escalations.</p>
                      </div>
                      <div className="sm:col-span-2">
                        <Input
                          value={draftPrefs.fullName}
                          onChange={(e) => setDraftPrefs({ ...draftPrefs, fullName: e.target.value })}
                        />
                      </div>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                      <div>
                        <Label className="text-sm font-medium">Date of birth</Label>
                        <p className="text-xs text-muted-foreground mt-0.5">Never shown publicly.</p>
                      </div>
                      <div className="sm:col-span-2">
                        <Input
                          type="date"
                          value={draftPrefs.dateOfBirth}
                          onChange={(e) => setDraftPrefs({ ...draftPrefs, dateOfBirth: e.target.value })}
                        />
                      </div>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                      <div>
                        <Label className="text-sm font-medium">Language</Label>
                        <p className="text-xs text-muted-foreground mt-0.5">Language used for dashboard and alerts.</p>
                      </div>
                      <div className="sm:col-span-2">
                        <select
                          value={draftPrefs.language}
                          onChange={(e) => setDraftPrefs({ ...draftPrefs, language: e.target.value as 'en' | 'vi' })}
                          className="flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-sm"
                        >
                          <option value="vi">Tiếng Việt</option>
                          <option value="en">English</option>
                        </select>
                      </div>
                    </div>
                  </CardContent>
                  <CardFooter className="justify-end gap-2 bg-muted/20">
                    <Button type="button" variant="ghost" size="sm" onClick={resetPrefs}>Reset</Button>
                    <Button type="button" size="sm" onClick={() => applyAndSavePrefs('Account settings updated')}>Save changes</Button>
                  </CardFooter>
                </Card>

                <Card className="border-border shadow-sm">
                  <CardHeader className="border-b border-border pb-4">
                    <CardTitle className="text-base">Password (OWASP ASVS)</CardTitle>
                    <CardDescription>Use a strong password you do not use anywhere else.</CardDescription>
                  </CardHeader>
                  <form onSubmit={handleChangePassword}>
                    <CardContent className="divide-y divide-border p-0">
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                        <div>
                          <Label htmlFor="cur-pw" className="text-sm font-medium">Current password</Label>
                          <p className="text-xs text-muted-foreground mt-0.5">Confirm it is you before making changes.</p>
                        </div>
                        <div className="sm:col-span-2">
                          <Input id="cur-pw" type="password" value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} required />
                        </div>
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                        <div>
                          <Label htmlFor="new-pw" className="text-sm font-medium">New password</Label>
                          <p className="text-xs text-muted-foreground mt-0.5">At least 8 characters, with a letter and a number.</p>
                        </div>
                        <div className="sm:col-span-2">
                          <Input id="new-pw" type="password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} minLength={8} required />
                        </div>
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                        <div>
                          <Label htmlFor="cfm-pw" className="text-sm font-medium">Confirm password</Label>
                          <p className="text-xs text-muted-foreground mt-0.5">Type the new password again.</p>
                        </div>
                        <div className="sm:col-span-2">
                          <Input id="cfm-pw" type="password" value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} minLength={8} required />
                        </div>
                      </div>
                    </CardContent>
                    <CardFooter className="justify-between bg-muted/20">
                      <span className="text-xs text-muted-foreground">Active sessions: {sessions.length}</span>
                      <div className="flex items-center gap-2">
                        <Button type="button" variant="outline" size="sm" onClick={handleLogoutAll}>
                          <LogOut size={13} className="mr-1.5" /> Logout all
                        </Button>
                        <Button type="submit" size="sm">Update password</Button>
                      </div>
                    </CardFooter>
                  </form>
                </Card>
              </>
            ))}

          {section === 'appearance' && (
            <Card className="border-border shadow-sm">
              <CardHeader className="border-b border-border pb-4">
                <CardTitle className="text-base">Appearance</CardTitle>
                <CardDescription>Customize how the dashboard looks across every page.</CardDescription>
              </CardHeader>
              <CardContent className="divide-y divide-border p-0">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-start">
                  <div>
                    <Label className="text-sm font-medium">Theme</Label>
                    <p className="text-xs text-muted-foreground mt-0.5">System follows your device setting.</p>
                  </div>
                  <div className="sm:col-span-2 grid grid-cols-3 gap-3">
                    {(['light', 'dark', 'system'] as const).map((t) => {
                      const active = draftPrefs.theme === t;
                      return (
                        <button
                          key={t}
                          type="button"
                          onClick={() => setDraftPrefs({ ...draftPrefs, theme: t })}
                          className="text-center space-y-1.5 group"
                        >
                          <div
                            className={`h-20 rounded-lg border-2 p-2 flex flex-col justify-between transition ${
                              active ? 'border-foreground' : 'border-border hover:border-muted-foreground/50'
                            } ${t === 'dark' ? 'bg-zinc-900' : t === 'light' ? 'bg-zinc-50' : 'bg-gradient-to-r from-zinc-50 to-zinc-900'}`}
                          >
                            <div className="h-2 w-10 rounded bg-zinc-400/50" />
                            <div className="h-2 w-14 rounded bg-zinc-400/40" />
                            <div className="h-2 w-8 rounded bg-zinc-400/30" />
                          </div>
                          <span className={`text-xs capitalize ${active ? 'font-semibold text-foreground' : 'text-muted-foreground'}`}>
                            {t}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                  <div>
                    <Label className="text-sm font-medium">Font</Label>
                    <p className="text-xs text-muted-foreground mt-0.5">Used for body text, tables and forms.</p>
                  </div>
                  <div className="sm:col-span-2">
                    <select
                      value={draftPrefs.font}
                      onChange={(e) => setDraftPrefs({ ...draftPrefs, font: e.target.value as AppPreferences['font'] })}
                      className="flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-sm"
                    >
                      <option value="default">Default (Inter)</option>
                      <option value="inter">System UI</option>
                      <option value="mono">JetBrains Mono</option>
                    </select>
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                  <div>
                    <Label className="text-sm font-medium">Display font</Label>
                    <p className="text-xs text-muted-foreground mt-0.5">Used for large numbers on stat cards.</p>
                  </div>
                  <div className="sm:col-span-2">
                    <select
                      value={draftPrefs.displayFont}
                      onChange={(e) => setDraftPrefs({ ...draftPrefs, displayFont: e.target.value as AppPreferences['displayFont'] })}
                      className="flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-sm"
                    >
                      <option value="mono">JetBrains Mono</option>
                      <option value="default">Default (Inter)</option>
                    </select>
                  </div>
                </div>
              </CardContent>
              <CardFooter className="justify-between bg-muted/20">
                <span className="text-xs text-muted-foreground">Saved in this browser.</span>
                <div className="flex items-center gap-2">
                  <Button type="button" variant="ghost" size="sm" onClick={resetPrefs}>Reset</Button>
                  <Button type="button" size="sm" onClick={() => applyAndSavePrefs('Appearance settings updated')}>Save changes</Button>
                </div>
              </CardFooter>
            </Card>
          )}

          {section === 'notifications' && (
            <Card className="border-border shadow-sm">
              <CardHeader className="border-b border-border pb-4">
                <CardTitle className="text-base">Notifications</CardTitle>
                <CardDescription>Choose what alerts appear across the Command Center.</CardDescription>
              </CardHeader>
              <CardContent className="divide-y divide-border p-0">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-start">
                  <div>
                    <Label className="text-sm font-medium">Notify me about</Label>
                    <p className="text-xs text-muted-foreground mt-0.5">Applies to in-app WebSocket alerts.</p>
                  </div>
                  <div className="sm:col-span-2 space-y-2.5 text-sm">
                    {[
                      { id: 'all', label: 'All new messages' },
                      { id: 'mentions', label: 'Escalations & DLQ alerts only' },
                      { id: 'nothing', label: 'Nothing (mute toasts)' },
                    ].map((opt) => (
                      <label key={opt.id} className="flex items-center gap-2.5 cursor-pointer">
                        <input
                          type="radio"
                          name="notifyAbout"
                          checked={draftPrefs.notifyAbout === opt.id}
                          onChange={() => setDraftPrefs({ ...draftPrefs, notifyAbout: opt.id as AppPreferences['notifyAbout'] })}
                          className="accent-primary"
                        />
                        <span>{opt.label}</span>
                      </label>
                    ))}
                  </div>
                </div>

                {[
                  { key: 'mobilePush', title: 'Mobile push notifications', desc: 'Send urgent escalation alerts to mobile.' },
                  { key: 'communicationEmails', title: 'Communication emails', desc: 'Receive emails about escalation activity.' },
                  { key: 'marketingEmails', title: 'Marketing emails', desc: 'Receive updates about new AI Engine features.' },
                  { key: 'socialEmails', title: 'Social emails', desc: 'Receive digests for social channel traffic.' },
                  { key: 'securityEmails', title: 'Security emails', desc: 'OWASP sign-in alerts and password changes.' },
                ].map((item) => {
                  const k = item.key as keyof AppPreferences;
                  return (
                    <div key={item.key} className="flex items-center justify-between gap-4 p-5">
                      <div>
                        <p className="text-sm font-medium">{item.title}</p>
                        <p className="text-xs text-muted-foreground mt-0.5">{item.desc}</p>
                      </div>
                      <ToggleSwitch
                        checked={Boolean(draftPrefs[k])}
                        onChange={(val) => setDraftPrefs({ ...draftPrefs, [k]: val })}
                      />
                    </div>
                  );
                })}
              </CardContent>
              <CardFooter className="justify-end gap-2 bg-muted/20">
                <Button type="button" variant="ghost" size="sm" onClick={resetPrefs}>Reset</Button>
                <Button type="button" size="sm" onClick={() => applyAndSavePrefs('Notification preferences updated')}>Save changes</Button>
              </CardFooter>
            </Card>
          )}

          {section === 'display' && (
            <Card className="border-border shadow-sm">
              <CardHeader className="border-b border-border pb-4">
                <CardTitle className="text-base">Display</CardTitle>
                <CardDescription>Adjust the dashboard layout. Changes apply across all pages after you save.</CardDescription>
              </CardHeader>
              <CardContent className="divide-y divide-border p-0">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                  <div>
                    <Label className="text-sm font-medium">Content width</Label>
                    <p className="text-xs text-muted-foreground mt-0.5">Centered limits pages to 1280px wide.</p>
                  </div>
                  <div className="sm:col-span-2 flex gap-1 p-1 rounded-lg bg-muted w-fit">
                    {(['full', 'centered'] as const).map((w) => (
                      <button
                        key={w}
                        type="button"
                        onClick={() => setDraftPrefs({ ...draftPrefs, contentWidth: w })}
                        className={`px-3 py-1 rounded-md text-xs font-medium transition ${
                          draftPrefs.contentWidth === w ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground'
                        }`}
                      >
                        {w === 'full' ? 'Full width' : 'Centered'}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                  <div>
                    <Label className="text-sm font-medium">Sidebar style</Label>
                    <p className="text-xs text-muted-foreground mt-0.5">How the sidebar sits next to page content.</p>
                  </div>
                  <div className="sm:col-span-2 flex gap-1 p-1 rounded-lg bg-muted w-fit">
                    {(['inset', 'sidebar', 'floating'] as const).map((st) => (
                      <button
                        key={st}
                        type="button"
                        onClick={() => setDraftPrefs({ ...draftPrefs, sidebarStyle: st })}
                        className={`px-3 py-1 rounded-md text-xs font-medium capitalize transition ${
                          draftPrefs.sidebarStyle === st ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground'
                        }`}
                      >
                        {st}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                  <div>
                    <Label className="text-sm font-medium">Collapsed sidebar</Label>
                    <p className="text-xs text-muted-foreground mt-0.5">What the sidebar shows when collapsed.</p>
                  </div>
                  <div className="sm:col-span-2 flex gap-1 p-1 rounded-lg bg-muted w-fit">
                    {(['icons', 'hidden'] as const).map((c) => (
                      <button
                        key={c}
                        type="button"
                        onClick={() => setDraftPrefs({ ...draftPrefs, collapsedSidebar: c })}
                        className={`px-3 py-1 rounded-md text-xs font-medium capitalize transition ${
                          draftPrefs.collapsedSidebar === c ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground'
                        }`}
                      >
                        {c}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 p-5 items-center">
                  <div>
                    <Label className="text-sm font-medium">Interface size</Label>
                    <p className="text-xs text-muted-foreground mt-0.5">Scales text and spacing across the dashboard.</p>
                  </div>
                  <div className="sm:col-span-2 flex gap-1 p-1 rounded-lg bg-muted w-fit">
                    {(['compact', 'default', 'large'] as const).map((sz) => (
                      <button
                        key={sz}
                        type="button"
                        onClick={() => setDraftPrefs({ ...draftPrefs, interfaceSize: sz })}
                        className={`px-3 py-1 rounded-md text-xs font-medium capitalize transition ${
                          draftPrefs.interfaceSize === sz ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground'
                        }`}
                      >
                        {sz}
                      </button>
                    ))}
                  </div>
                </div>
              </CardContent>
              <CardFooter className="justify-between bg-muted/20">
                <span className="text-xs text-muted-foreground">Saved in this browser.</span>
                <div className="flex items-center gap-2">
                  <Button type="button" variant="ghost" size="sm" onClick={resetPrefs}>Reset</Button>
                  <Button type="button" size="sm" onClick={() => applyAndSavePrefs('Display settings updated')}>Save changes</Button>
                </div>
              </CardFooter>
            </Card>
          )}

          {section === 'ai' &&
            (!token || !user ? (
              renderAuthGate('AI Keys & Local AI')
            ) : (
              <Card className="border-border shadow-sm">
                <CardHeader>
                  <CardTitle className="text-base">Xoay API Key &amp; Kết nối AI Local</CardTitle>
                  <CardDescription>
                    Quản lý Key Pool (tránh rate-limit khi demo) hoặc chuyển sang Ollama Local 100% bảo mật
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-5">
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div className="space-y-2">
                      <Label htmlFor="provider-select">AI Provider</Label>
                      <select
                        id="provider-select"
                        value={provider}
                        onChange={(e) => {
                          const next = e.target.value as AIProvider;
                          setProvider(next);
                          const found = PROVIDERS.find((p) => p.value === next);
                          if (found) setModelName(found.defaultModel);
                        }}
                        className="flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-sm text-foreground"
                      >
                        {PROVIDERS.map((p) => (
                          <option key={p.value} value={p.value}>{p.label}</option>
                        ))}
                      </select>
                    </div>

                    <div className="space-y-2">
                      <Label htmlFor="model-name">Model Name</Label>
                      <Input id="model-name" value={modelName} onChange={(e) => setModelName(e.target.value)} className="font-mono" />
                    </div>
                  </div>

                  <Separator />

                  <div className="space-y-3 p-4 rounded-lg bg-muted/40 border border-border">
                    <div className="flex items-center justify-between">
                      <Label className="text-sm font-semibold flex items-center gap-2">
                        <Cpu size={16} /> API Key Pool ({config?.key_count ?? 0} keys)
                      </Label>
                      <div className="flex gap-2">
                        <Button type="button" size="sm" variant="outline" onClick={handleRotateKey} disabled={(config?.key_count ?? 0) < 2}>
                          <RefreshCw size={14} className="mr-1.5" /> Xoay Key ngay
                        </Button>
                        {(config?.key_count ?? 0) > 0 && (
                          <Button type="button" size="sm" variant="ghost" onClick={() => { setRawKeysToSave([]); handleSaveAIConfig([]); }}>
                            <Trash2 size={14} className="text-rose-500" />
                          </Button>
                        )}
                      </div>
                    </div>

                    <div className="flex gap-2">
                      <Input
                        type="password"
                        value={newKeyInput}
                        onChange={(e) => setNewKeyInput(e.target.value)}
                        placeholder="Nhập API Key mới (sk-... hoặc or-...)"
                        className="font-mono bg-background"
                      />
                      <Button type="button" onClick={handleAddKey} disabled={!newKeyInput.trim()}>
                        <Plus size={16} className="mr-1" /> Thêm Key
                      </Button>
                    </div>

                    <div className="flex flex-wrap gap-2 pt-1">
                      {config?.masked_keys.map((masked, idx) => {
                        const isActive = idx === config.active_key_index;
                        return (
                          <Badge key={`${masked}-${idx}`} variant={isActive ? 'default' : 'secondary'} className="font-mono">
                            #{idx + 1} {masked} {isActive ? '(ACTIVE)' : ''}
                          </Badge>
                        );
                      })}
                    </div>
                  </div>

                  <div className="space-y-3 p-4 rounded-lg bg-muted/40 border border-border">
                    <Label htmlFor="local-endpoint" className="text-sm font-semibold flex items-center gap-2">
                      <Server size={16} /> Kết nối AI Local (Ollama / LM Studio)
                    </Label>
                    <div className="flex gap-2">
                      <Input
                        id="local-endpoint"
                        value={localEndpoint}
                        onChange={(e) => setLocalEndpoint(e.target.value)}
                        className="font-mono bg-background"
                      />
                      <Button type="button" variant="outline" onClick={handleTestLocal}>Test Kết Nối</Button>
                    </div>

                    {localTestResult && (
                      <Alert className={localTestResult.connected ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-700 dark:text-emerald-200' : 'bg-rose-500/10 border-rose-500/30 text-rose-700 dark:text-rose-200'}>
                        <AlertTitle>{localTestResult.connected ? 'Local AI Online' : 'Offline'}</AlertTitle>
                        <AlertDescription>{localTestResult.detail}</AlertDescription>
                      </Alert>
                    )}
                  </div>
                </CardContent>
                <CardFooter className="justify-end">
                  <Button type="button" size="sm" onClick={() => handleSaveAIConfig()} disabled={savingAI}>
                    <Save size={14} className="mr-1.5" /> {savingAI ? 'Đang lưu...' : 'Save changes'}
                  </Button>
                </CardFooter>
              </Card>
            ))}
        </div>
      </div>
    </div>
  );
}
