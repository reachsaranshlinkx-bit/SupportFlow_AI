'use client';

import React, { Suspense, useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { AlertTriangle, Loader2, RefreshCw } from 'lucide-react';

import { useAuth } from '@/lib/auth';
import { createLoginRedirectUrl } from '@/lib/auth/login-utils';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';

/**
 * Accessible full-shell loading skeleton matching SupportFlow AppShell theme.
 * Prevents layout shifts while the user session is being restored or verified.
 */
export function AuthGuardSkeleton() {
  return (
    <div
      role="status"
      aria-label="Loading application..."
      className="flex h-screen overflow-hidden bg-background"
    >
      {/* Sidebar placeholder skeleton */}
      <div className="hidden md:flex w-64 flex-col border-r bg-card/40 p-4 space-y-6">
        <div className="flex items-center gap-2.5 px-2">
          <Skeleton className="h-9 w-9 rounded-lg" />
          <Skeleton className="h-5 w-32" />
        </div>
        <div className="space-y-2 pt-2">
          <Skeleton className="h-8 w-full rounded-md" />
          <Skeleton className="h-8 w-full rounded-md" />
          <Skeleton className="h-8 w-full rounded-md" />
          <Skeleton className="h-8 w-full rounded-md" />
          <Skeleton className="h-8 w-full rounded-md" />
        </div>
      </div>

      {/* Main content placeholder skeleton */}
      <div className="flex flex-1 flex-col overflow-hidden min-w-0">
        {/* Topbar placeholder skeleton */}
        <div className="flex h-14 items-center justify-between border-b px-6 bg-card/20">
          <Skeleton className="h-5 w-44" />
          <div className="flex items-center gap-3">
            <Skeleton className="h-8 w-8 rounded-full" />
          </div>
        </div>

        {/* Page body placeholder skeleton */}
        <div className="flex-1 p-6 md:p-8 space-y-6 bg-muted/20 overflow-y-auto">
          <div className="space-y-2">
            <Skeleton className="h-8 w-60" />
            <Skeleton className="h-4 w-96" />
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <Skeleton className="h-28 rounded-xl" />
            <Skeleton className="h-28 rounded-xl" />
            <Skeleton className="h-28 rounded-xl" />
            <Skeleton className="h-28 rounded-xl" />
          </div>
          <Skeleton className="h-64 rounded-xl" />
        </div>
      </div>
    </div>
  );
}

/**
 * Internal guard component reading navigation hooks and auth state.
 */
function AuthGuardInternal({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { status, isAuthenticated, isLoading, error, refresh } = useAuth();
  const [isRetrying, setIsRetrying] = useState(false);

  // Unauthenticated user redirection effect
  useEffect(() => {
    if (status === 'unauthenticated') {
      const redirectUrl = createLoginRedirectUrl(pathname, searchParams);
      router.replace(redirectUrl);
    }
  }, [status, pathname, searchParams, router]);

  // 1. Loading State: session restoration or initial token check in progress
  if (isLoading || status === 'loading') {
    return <AuthGuardSkeleton />;
  }

  // 2. Error State: session restoration failed due to network or server failure
  // Does NOT misclassify user as unauthenticated; offers explicit user-initiated retry
  if (status === 'error') {
    const handleRetry = async () => {
      if (isRetrying) return;
      setIsRetrying(true);
      try {
        await refresh();
      } catch {
        // AuthProvider handles error state update internally
      } finally {
        setIsRetrying(false);
      }
    };

    return (
      <div className="flex min-h-screen items-center justify-center bg-muted/20 p-4">
        <Card className="w-full max-w-md shadow-lg border-border/80">
          <CardHeader className="text-center pb-2">
            <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-destructive/10 text-destructive">
              <AlertTriangle className="h-6 w-6" />
            </div>
            <CardTitle className="text-xl">Authentication Error</CardTitle>
            <CardDescription className="text-sm pt-1">
              {error || 'Unable to verify your session due to a network or server issue.'}
            </CardDescription>
          </CardHeader>
          <CardContent className="text-center text-xs text-muted-foreground pb-4">
            Please check your connection and try again. Your session could not be confirmed.
          </CardContent>
          <CardFooter className="flex flex-col gap-2">
            <Button
              onClick={handleRetry}
              disabled={isRetrying}
              className="w-full"
            >
              {isRetrying ? (
                <>
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  Retrying session...
                </>
              ) : (
                <>
                  <RefreshCw className="mr-2 h-4 w-4" />
                  Retry Connection
                </>
              )}
            </Button>
            <Button
              variant="ghost"
              asChild
              className="w-full text-xs text-muted-foreground hover:text-foreground"
            >
              <Link href="/login">Return to Sign In</Link>
            </Button>
          </CardFooter>
        </Card>
      </div>
    );
  }

  // 3. Unauthenticated State: waiting for redirect to execute
  if (!isAuthenticated || status === 'unauthenticated') {
    return <AuthGuardSkeleton />;
  }

  // 4. Authenticated State: render protected application content
  return <>{children}</>;
}

/**
 * Client-side Route Guard for SupportFlow AI application area.
 * Wraps protected AppShell and child pages to enforce authentication.
 */
export function AuthGuard({ children }: { children: React.ReactNode }) {
  return (
    <Suspense fallback={<AuthGuardSkeleton />}>
      <AuthGuardInternal>{children}</AuthGuardInternal>
    </Suspense>
  );
}
