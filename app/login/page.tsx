'use client';

import React, { Suspense, useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import {
  Sparkles,
  ArrowRight,
  Zap,
  ShieldCheck,
  BrainCircuit,
  AlertCircle,
  Loader2,
} from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Separator } from '@/components/ui/separator';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { useAuth } from '@/lib/auth';
import {
  getSafeRedirectUrl,
  mapAuthError,
  validateEmail,
  validatePassword,
} from '@/lib/auth/login-utils';

export function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { login, isAuthenticated, isLoading } = useAuth();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [rememberMe, setRememberMe] = useState(true);

  const [fieldErrors, setFieldErrors] = useState<{ email?: string; password?: string }>({});
  const [authError, setAuthError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const redirectTarget = getSafeRedirectUrl(searchParams.get('redirect'), '/dashboard');

  // Redirect if already authenticated
  useEffect(() => {
    if (isAuthenticated && !isLoading) {
      router.replace(redirectTarget);
    }
  }, [isAuthenticated, isLoading, redirectTarget, router]);

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();

    if (isSubmitting || isLoading) {
      return;
    }

    setAuthError(null);

    // Validate inputs
    const errors: { email?: string; password?: string } = {};
    const emailErr = validateEmail(email);
    if (emailErr) errors.email = emailErr;

    const passwordErr = validatePassword(password);
    if (passwordErr) errors.password = passwordErr;

    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      return;
    }

    setFieldErrors({});
    setIsSubmitting(true);

    try {
      await login(email.trim(), password);
      router.replace(redirectTarget);
    } catch (err) {
      const mapped = mapAuthError(err);
      setAuthError(mapped.message);
      if (mapped.field) {
        setFieldErrors((prev) => ({ ...prev, [mapped.field as string]: mapped.message }));
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  if (isAuthenticated && !isLoading) {
    return (
      <div className="flex flex-col items-center justify-center space-y-3 py-12 text-center">
        <Loader2 className="h-8 w-8 animate-spin text-primary" />
        <p className="text-sm text-muted-foreground">Redirecting to your workspace...</p>
      </div>
    );
  }

  return (
    <div className="w-full max-w-sm space-y-8">
      <div className="space-y-2 text-center lg:hidden">
        <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-lg bg-primary text-primary-foreground">
          <Sparkles className="h-6 w-6" />
        </div>
        <h1 className="text-xl font-semibold">SupportFlow AI</h1>
      </div>

      <div className="space-y-2">
        <h2 className="text-2xl font-semibold tracking-tight">Welcome back</h2>
        <p className="text-sm text-muted-foreground">Sign in to your workspace to continue.</p>
      </div>

      {authError && (
        <Alert variant="destructive" role="alert" className="animate-in fade-in-50">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription>{authError}</AlertDescription>
        </Alert>
      )}

      <form className="space-y-4" onSubmit={handleSubmit} noValidate>
        <div className="space-y-2">
          <label htmlFor="email" className="text-sm font-medium leading-none">
            Email
          </label>
          <Input
            id="email"
            type="email"
            placeholder="you@company.com"
            value={email}
            onChange={(e) => {
              setEmail(e.target.value);
              if (fieldErrors.email) {
                setFieldErrors((prev) => ({ ...prev, email: undefined }));
              }
            }}
            disabled={isSubmitting}
            aria-invalid={!!fieldErrors.email}
            aria-describedby={fieldErrors.email ? 'email-error' : undefined}
            autoComplete="email"
            required
          />
          {fieldErrors.email && (
            <p id="email-error" className="text-xs text-destructive font-medium" role="alert">
              {fieldErrors.email}
            </p>
          )}
        </div>

        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <label htmlFor="password" className="text-sm font-medium leading-none">
              Password
            </label>
            <Link
              href="#"
              className="text-xs text-muted-foreground hover:text-foreground transition-colors"
            >
              Forgot password?
            </Link>
          </div>
          <Input
            id="password"
            type="password"
            placeholder="••••••••"
            value={password}
            onChange={(e) => {
              setPassword(e.target.value);
              if (fieldErrors.password) {
                setFieldErrors((prev) => ({ ...prev, password: undefined }));
              }
            }}
            disabled={isSubmitting}
            aria-invalid={!!fieldErrors.password}
            aria-describedby={fieldErrors.password ? 'password-error' : undefined}
            autoComplete="current-password"
            required
          />
          {fieldErrors.password && (
            <p id="password-error" className="text-xs text-destructive font-medium" role="alert">
              {fieldErrors.password}
            </p>
          )}
        </div>

        <div className="flex items-center gap-2">
          <input
            type="checkbox"
            id="remember"
            checked={rememberMe}
            onChange={(e) => setRememberMe(e.target.checked)}
            disabled={isSubmitting}
            className="h-4 w-4 rounded border-input accent-primary cursor-pointer disabled:cursor-not-allowed"
          />
          <label htmlFor="remember" className="text-sm text-muted-foreground select-none cursor-pointer">
            Keep me signed in for 30 days
          </label>
        </div>

        <Button
          type="submit"
          className="w-full"
          size="lg"
          disabled={isSubmitting || isLoading}
          aria-busy={isSubmitting || isLoading}
        >
          {isSubmitting ? (
            <>
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              Signing in...
            </>
          ) : isLoading ? (
            <>
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              Checking session...
            </>
          ) : (
            <>
              Sign in
              <ArrowRight className="ml-2 h-4 w-4" />
            </>
          )}
        </Button>
      </form>

      <div className="relative">
        <Separator />
        <span className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 bg-background px-3 text-xs text-muted-foreground">
          or continue with
        </span>
      </div>

      <div className="grid grid-cols-2 gap-3">
        <Button
          type="button"
          variant="outline"
          className="w-full opacity-60 cursor-not-allowed"
          disabled
          title="Google sign-in is currently unavailable"
          aria-label="Google sign-in (currently unavailable)"
        >
          <svg className="mr-2 h-4 w-4" viewBox="0 0 24 24">
            <path
              fill="currentColor"
              d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"
            />
            <path
              fill="currentColor"
              opacity=".6"
              d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"
            />
          </svg>
          Google
        </Button>
        <Button
          type="button"
          variant="outline"
          className="w-full opacity-60 cursor-not-allowed"
          disabled
          title="Single sign-on (SSO) is currently unavailable"
          aria-label="Single sign-on (currently unavailable)"
        >
          <svg className="mr-2 h-4 w-4" viewBox="0 0 24 24" fill="currentColor">
            <path d="M16.365 1.43c0 1.14-.493 2.27-1.177 3.08-.744.9-1.99 1.57-2.987 1.57-.12 0-.23-.02-.3-.03-.01-.06-.04-.22-.04-.39 0-1.15.572-2.34 1.206-2.98.804-.87 2.077-1.51 3.127-1.52.04.15.05.23.05.27z" />
          </svg>
          SSO
        </Button>
      </div>

      <p className="text-center text-sm text-muted-foreground">
        Don&apos;t have an account?{' '}
        <Link href="#" className="font-medium text-primary hover:underline">
          Start a free trial
        </Link>
      </p>
    </div>
  );
}

export default function LoginPage() {
  return (
    <div className="flex min-h-screen">
      {/* Left panel — branding */}
      <div className="relative hidden w-1/2 flex-col justify-between overflow-hidden bg-zinc-950 p-12 text-white lg:flex">
        <div className="absolute inset-0 bg-grid opacity-20" />
        <div className="absolute -left-32 top-1/4 h-72 w-72 rounded-full bg-primary/30 blur-3xl" />
        <div className="absolute -right-20 bottom-1/4 h-72 w-72 rounded-full bg-info/20 blur-3xl" />

        <Link href="/" className="relative flex items-center gap-2.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary">
            <Sparkles className="h-5 w-5" />
          </div>
          <span className="text-lg font-semibold tracking-tight">SupportFlow AI</span>
        </Link>

        <div className="relative space-y-6">
          <h2 className="text-3xl font-semibold leading-tight tracking-tight">
            The intelligent support platform your team will love.
          </h2>
          <p className="max-w-md text-zinc-400">
            Resolve tickets faster with AI-powered suggestions, a unified knowledge base, and
            automated workflows — all in one place.
          </p>

          <div className="grid grid-cols-1 gap-4 pt-4 sm:grid-cols-2">
            {[
              { icon: BrainCircuit, title: 'AI Assist', desc: 'Draft replies in seconds' },
              { icon: Zap, title: 'Workflows', desc: 'Automate the busywork' },
              { icon: ShieldCheck, title: 'Secure', desc: 'SOC 2 Type II compliant' },
              { icon: Sparkles, title: 'Smart Routing', desc: 'Right agent, every time' },
            ].map((f) => (
              <div
                key={f.title}
                className="rounded-xl border border-white/10 bg-white/5 p-4 backdrop-blur-sm transition-colors hover:border-white/20"
              >
                <f.icon className="h-5 w-5 text-primary" />
                <p className="mt-2.5 text-sm font-medium">{f.title}</p>
                <p className="text-xs text-zinc-400">{f.desc}</p>
              </div>
            ))}
          </div>
        </div>

        <p className="relative text-xs text-zinc-500">
          © 2025 SupportFlow AI, Inc. All rights reserved.
        </p>
      </div>

      {/* Right panel — form container with Suspense for useSearchParams */}
      <div className="flex w-full flex-col items-center justify-center bg-background px-6 lg:w-1/2">
        <Suspense
          fallback={
            <div className="flex w-full max-w-sm flex-col items-center justify-center space-y-4 py-12">
              <Loader2 className="h-8 w-8 animate-spin text-primary" />
              <p className="text-sm text-muted-foreground">Loading...</p>
            </div>
          }
        >
          <LoginForm />
        </Suspense>
      </div>
    </div>
  );
}
