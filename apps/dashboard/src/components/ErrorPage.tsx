import { Component, type ErrorInfo, type ReactNode } from 'react';
import { ArrowLeft, FileQuestion, Home, RefreshCw, ServerCrash, ShieldAlert } from 'lucide-react';
import { Button } from '@/components/ui/button';

export type ErrorCode = 404 | 500 | 403;

interface ErrorPageProps {
  code: ErrorCode;
  onGoBack?: () => void;
  onGoDashboard: () => void;
  onRetry?: () => void;
}

const ERROR_CONFIG: Record<
  ErrorCode,
  {
    title: string;
    description: string;
    icon: typeof FileQuestion;
  }
> = {
  404: {
    title: 'Page not found',
    description:
      'The page you are looking for does not exist or has been moved. Check the URL or head back to the dashboard.',
    icon: FileQuestion,
  },
  500: {
    title: 'Internal server error',
    description:
      'Something went wrong on our end. Try again in a moment, or go back to the dashboard.',
    icon: ServerCrash,
  },
  403: {
    title: 'Access denied',
    description:
      'You do not have permission to view this page. Ask an administrator for access if you think this is a mistake.',
    icon: ShieldAlert,
  },
};

export default function ErrorPage({ code, onGoBack, onGoDashboard, onRetry }: ErrorPageProps) {
  const cfg = ERROR_CONFIG[code];
  const Icon = cfg.icon;

  return (
    <div className="min-h-[70vh] w-full flex items-center justify-center p-6 bg-background text-foreground">
      <div className="max-w-md w-full text-center space-y-5">
        <div className="mx-auto w-11 h-11 rounded-xl border border-border bg-muted/60 flex items-center justify-center text-muted-foreground">
          <Icon size={20} />
        </div>

        <div className="space-y-2">
          <p className="text-xs font-mono text-muted-foreground">Error: {code}</p>
          <h1 className="text-2xl font-semibold tracking-tight">{cfg.title}</h1>
          <p className="text-sm text-muted-foreground leading-relaxed">{cfg.description}</p>
        </div>

        <div className="flex items-center justify-center gap-3 pt-1">
          {code === 500 ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onRetry ?? (() => window.location.reload())}
            >
              <RefreshCw size={14} className="mr-1.5" /> Try again
            </Button>
          ) : (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onGoBack ?? (() => window.history.back())}
            >
              <ArrowLeft size={14} className="mr-1.5" /> Go back
            </Button>
          )}

          <Button type="button" size="sm" onClick={onGoDashboard}>
            <Home size={14} className="mr-1.5" /> Go to dashboard
          </Button>
        </div>
      </div>
    </div>
  );
}

interface ErrorBoundaryProps {
  children: ReactNode;
  onGoDashboard: () => void;
}

interface ErrorBoundaryState {
  hasError: boolean;
}

export class DashboardErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('Dashboard runtime error:', error, info);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen flex items-center justify-center bg-background">
          <ErrorPage
            code={500}
            onRetry={() => this.setState({ hasError: false })}
            onGoDashboard={() => {
              this.setState({ hasError: false });
              this.props.onGoDashboard();
            }}
          />
        </div>
      );
    }
    return this.props.children;
  }
}
