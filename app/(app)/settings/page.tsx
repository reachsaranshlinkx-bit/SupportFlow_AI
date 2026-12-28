'use client';

import * as React from 'react';
import { useState } from 'react';
import {
  Settings as SettingsIcon,
  Bot,
  Bell,
  Shield,
  Users,
  Webhook,
  Save,
  AlertCircle,
  CheckCircle2,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Switch } from '@/components/ui/switch';
import { Separator } from '@/components/ui/separator';
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/components/ui/tabs';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Label } from '@/components/ui/label';
import {
  canEditWorkspaceSettings,
  formatWorkspaceApiError,
  isWorkspaceSaveCurrent,
  validateWorkspaceSettingsInput,
} from '@/components/settings/workspace-settings-helpers';
import { getWorkspace, updateWorkspace } from '@/lib/api/workspaces';
import { useAuth } from '@/lib/auth/use-auth';

function ToggleRow({
  title,
  description,
  defaultChecked,
  disabled,
}: {
  title: string;
  description: string;
  defaultChecked?: boolean;
  disabled?: boolean;
}) {
  const [on, setOn] = useState(defaultChecked ?? false);
  return (
    <div className="flex items-center justify-between gap-4 py-3">
      <div className="space-y-0.5">
        <p className="text-sm font-medium">{title}</p>
        <p className="text-xs text-muted-foreground">{description}</p>
      </div>
      <Switch checked={on} onCheckedChange={setOn} disabled={disabled} />
    </div>
  );
}

export default function SettingsPage() {
  const { activeWorkspace, isLoading: authLoading } = useAuth();
  const activeWorkspaceId = activeWorkspace?.workspace_id ?? null;
  const canEdit = canEditWorkspaceSettings(activeWorkspace?.role);

  const [name, setName] = useState('');
  const [slug, setSlug] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null);

  const loadGenRef = React.useRef(0);
  const loadAbortRef = React.useRef<AbortController | null>(null);
  const saveGenRef = React.useRef(0);
  const saveAbortRef = React.useRef<AbortController | null>(null);
  const saveInFlightRef = React.useRef(false);
  const activeWorkspaceIdRef = React.useRef<string | null>(activeWorkspaceId);

  React.useLayoutEffect(() => {
    activeWorkspaceIdRef.current = activeWorkspaceId;
  }, [activeWorkspaceId]);

  const loadWorkspace = React.useCallback((workspaceId: string) => {
    loadAbortRef.current?.abort();
    const controller = new AbortController();
    loadAbortRef.current = controller;
    const gen = ++loadGenRef.current;

    Promise.resolve().then(() => {
      if (controller.signal.aborted || loadGenRef.current !== gen) return;
      setIsLoading(true);
      setLoadError(null);
      setSaveError(null);
      setSaveSuccess(null);
    });

    getWorkspace(workspaceId, { signal: controller.signal })
      .then((ws) => {
        if (controller.signal.aborted || loadGenRef.current !== gen) return;
        setName(ws.name);
        setSlug(ws.slug);
        setIsLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || loadGenRef.current !== gen) return;
        setIsLoading(false);
        setLoadError(formatWorkspaceApiError(err));
      });
  }, []);

  React.useEffect(() => {
    saveAbortRef.current?.abort();
    saveAbortRef.current = null;
    saveGenRef.current += 1;
    saveInFlightRef.current = false;

    if (!activeWorkspaceId) {
      loadAbortRef.current?.abort();
      loadAbortRef.current = null;
      loadGenRef.current += 1;
      Promise.resolve().then(() => {
        if (activeWorkspaceIdRef.current !== null) return;
        setIsLoading(false);
        setIsSaving(false);
        setLoadError(null);
        setSaveError(null);
        setSaveSuccess(null);
        setName('');
        setSlug('');
      });
      return;
    }

    Promise.resolve().then(() => {
      if (activeWorkspaceIdRef.current !== activeWorkspaceId) return;
      setIsSaving(false);
    });

    loadWorkspace(activeWorkspaceId);
    return () => {
      loadAbortRef.current?.abort();
      loadAbortRef.current = null;
      saveAbortRef.current?.abort();
      saveAbortRef.current = null;
      saveGenRef.current += 1;
      saveInFlightRef.current = false;
    };
  }, [activeWorkspaceId, loadWorkspace]);

  const handleSaveGeneral = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeWorkspaceId || !canEdit || saveInFlightRef.current) return;

    const validation = validateWorkspaceSettingsInput(name, slug);
    if (!validation.valid) {
      setSaveError(validation.error);
      setSaveSuccess(null);
      return;
    }

    const targetWorkspaceId = activeWorkspaceId;
    const controller = new AbortController();
    saveAbortRef.current = controller;
    const gen = ++saveGenRef.current;

    saveInFlightRef.current = true;
    setIsSaving(true);
    setSaveError(null);
    setSaveSuccess(null);

    try {
      const updated = await updateWorkspace(
        targetWorkspaceId,
        {
          name: validation.name,
          slug: validation.slug,
        },
        { signal: controller.signal }
      );
      if (
        !isWorkspaceSaveCurrent({
          aborted: controller.signal.aborted,
          saveGen: gen,
          currentGen: saveGenRef.current,
          targetWorkspaceId,
          activeWorkspaceId: activeWorkspaceIdRef.current,
        })
      ) {
        return;
      }
      setName(updated.name);
      setSlug(updated.slug);
      setSaveSuccess('Workspace settings saved.');
    } catch (err: unknown) {
      if (
        !isWorkspaceSaveCurrent({
          aborted: controller.signal.aborted,
          saveGen: gen,
          currentGen: saveGenRef.current,
          targetWorkspaceId,
          activeWorkspaceId: activeWorkspaceIdRef.current,
        })
      ) {
        return;
      }
      setSaveError(formatWorkspaceApiError(err));
    } finally {
      if (
        isWorkspaceSaveCurrent({
          aborted: false,
          saveGen: gen,
          currentGen: saveGenRef.current,
          targetWorkspaceId,
          activeWorkspaceId: activeWorkspaceIdRef.current,
        })
      ) {
        saveInFlightRef.current = false;
        setIsSaving(false);
        saveAbortRef.current = null;
      }
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings"
        description="Manage your workspace general settings and preview upcoming preferences"
      />

      <Tabs defaultValue="general">
        <TabsList className="h-auto flex-wrap">
          <TabsTrigger value="general" className="gap-1.5">
            <SettingsIcon className="h-4 w-4" />
            General
          </TabsTrigger>
          <TabsTrigger value="ai" className="gap-1.5">
            <Bot className="h-4 w-4" />
            AI
          </TabsTrigger>
          <TabsTrigger value="notifications" className="gap-1.5">
            <Bell className="h-4 w-4" />
            Notifications
          </TabsTrigger>
          <TabsTrigger value="security" className="gap-1.5">
            <Shield className="h-4 w-4" />
            Security
          </TabsTrigger>
          <TabsTrigger value="team" className="gap-1.5">
            <Users className="h-4 w-4" />
            Team
          </TabsTrigger>
          <TabsTrigger value="integrations" className="gap-1.5">
            <Webhook className="h-4 w-4" />
            Integrations
          </TabsTrigger>
        </TabsList>

        {/* General */}
        <TabsContent value="general" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Workspace</CardTitle>
              <CardDescription className="text-xs">
                Basic information about your support workspace
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {authLoading || isLoading ? (
                <p className="text-xs text-muted-foreground">
                  Loading workspace settings...
                </p>
              ) : !activeWorkspaceId ? (
                <p className="text-xs text-muted-foreground">
                  Select a workspace to view settings.
                </p>
              ) : (
                <form onSubmit={handleSaveGeneral} className="space-y-4">
                  {loadError && (
                    <div className="flex items-center justify-between rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                      <span className="flex items-center gap-1.5">
                        <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                        {loadError}
                      </span>
                      <button
                        type="button"
                        onClick={() => loadWorkspace(activeWorkspaceId)}
                        className="font-medium underline underline-offset-2"
                      >
                        Retry
                      </button>
                    </div>
                  )}

                  {saveError && (
                    <div className="flex items-center gap-1.5 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                      <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                      <span>{saveError}</span>
                    </div>
                  )}

                  {saveSuccess && (
                    <div className="flex items-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-400">
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                      <span>{saveSuccess}</span>
                    </div>
                  )}

                  <div className="grid gap-4 sm:grid-cols-2">
                    <div className="space-y-2">
                      <Label htmlFor="ws-name">Workspace name</Label>
                      <Input
                        id="ws-name"
                        value={name}
                        onChange={(e) => {
                          setName(e.target.value);
                          setSaveError(null);
                          setSaveSuccess(null);
                        }}
                        disabled={!canEdit || isSaving}
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="ws-slug">Workspace slug</Label>
                      <Input
                        id="ws-slug"
                        value={slug}
                        onChange={(e) => {
                          setSlug(e.target.value);
                          setSaveError(null);
                          setSaveSuccess(null);
                        }}
                        disabled={!canEdit || isSaving}
                      />
                    </div>
                  </div>

                  {canEdit ? (
                    <div className="flex justify-end">
                      <Button type="submit" size="sm" disabled={isSaving || !!loadError}>
                        <Save className="mr-2 h-4 w-4" />
                        {isSaving ? 'Saving...' : 'Save workspace settings'}
                      </Button>
                    </div>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      Read-only: only workspace Admins and Owners can edit workspace settings.
                    </p>
                  )}
                </form>
              )}

              <Separator />

              <div className="space-y-2 opacity-75">
                <p className="text-xs font-medium text-muted-foreground">
                  Regional preferences (Preview — Coming Soon)
                </p>
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-2">
                    <Label>Default timezone</Label>
                    <Select defaultValue="utc" disabled>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="utc">UTC (Coordinated Universal Time)</SelectItem>
                        <SelectItem value="est">EST (Eastern)</SelectItem>
                        <SelectItem value="pst">PST (Pacific)</SelectItem>
                        <SelectItem value="cet">CET (Central European)</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2">
                    <Label>Default language</Label>
                    <Select defaultValue="en" disabled>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="en">English</SelectItem>
                        <SelectItem value="es">Spanish</SelectItem>
                        <SelectItem value="fr">French</SelectItem>
                        <SelectItem value="de">German</SelectItem>
                        <SelectItem value="ja">Japanese</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>
              </div>
            </CardContent>
          </Card>

          <Card className="opacity-75">
            <CardHeader>
              <CardTitle className="text-base">Branding (Preview — Coming Soon)</CardTitle>
              <CardDescription className="text-xs">
                Customize how the help center looks to customers
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-1 divide-y">
              <ToggleRow title="Custom domain" description="Serve your help center from help.yourcompany.com" defaultChecked disabled />
              <ToggleRow title="White-label UI" description="Remove SupportFlow branding from customer-facing pages" disabled />
              <ToggleRow title="Dark mode for portal" description="Let customers switch to a dark theme" defaultChecked disabled />
            </CardContent>
          </Card>
        </TabsContent>

        {/* AI */}
        <TabsContent value="ai" className="space-y-4">
          <Card className="opacity-75">
            <CardHeader>
              <CardTitle className="text-base">AI Assistant (Preview — Coming Soon)</CardTitle>
              <CardDescription className="text-xs">
                Configure how the AI behaves and what it can do
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="ai-tone">Reply tone</Label>
                <Select defaultValue="friendly" disabled>
                  <SelectTrigger id="ai-tone">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="friendly">Friendly & professional</SelectItem>
                    <SelectItem value="formal">Formal</SelectItem>
                    <SelectItem value="concise">Concise</SelectItem>
                    <SelectItem value="empathetic">Empathetic</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-2">
                <Label htmlFor="ai-prompt">Custom instructions</Label>
                <Textarea
                  id="ai-prompt"
                  rows={4}
                  disabled
                  defaultValue="Always greet the customer by name. Reference the ticket ID. Offer a single clear next step. Never promise refunds without agent approval."
                />
              </div>
              <Separator />
              <div className="divide-y">
                <ToggleRow title="Auto-draft replies" description="AI drafts a suggested reply for every new ticket" defaultChecked disabled />
                <ToggleRow title="Sentiment detection" description="Flag negative conversations for escalation" defaultChecked disabled />
                <ToggleRow title="Auto-resolve low-confidence" description="AI can resolve tickets it is 95%+ confident about" disabled />
                <ToggleRow title="Knowledge auto-indexing" description="Automatically index new KB articles for AI search" defaultChecked disabled />
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* Notifications */}
        <TabsContent value="notifications" className="space-y-4">
          <Card className="opacity-75">
            <CardHeader>
              <CardTitle className="text-base">Email Notifications (Preview — Coming Soon)</CardTitle>
              <CardDescription className="text-xs">
                Choose what triggers an email to your team
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y">
              <ToggleRow title="New ticket assigned" description="Email the agent when a ticket is assigned to them" defaultChecked disabled />
              <ToggleRow title="Escalation alerts" description="Email leads when a ticket is escalated" defaultChecked disabled />
              <ToggleRow title="SLA breach warnings" description="Email 1 hour before an SLA is about to breach" defaultChecked disabled />
              <ToggleRow title="Daily summary" description="A digest of yesterday's activity at 9:00 AM" disabled />
            </CardContent>
          </Card>
          <Card className="opacity-75">
            <CardHeader>
              <CardTitle className="text-base">In-App Notifications (Preview — Coming Soon)</CardTitle>
              <CardDescription className="text-xs">
                Real-time alerts inside the dashboard
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y">
              <ToggleRow title="Mentions" description="When someone @-mentions you in a ticket" defaultChecked disabled />
              <ToggleRow title="AI completions" description="When the AI finishes drafting a reply" defaultChecked disabled />
              <ToggleRow title="Workflow failures" description="When an automated workflow fails" defaultChecked disabled />
            </CardContent>
          </Card>
        </TabsContent>

        {/* Security */}
        <TabsContent value="security" className="space-y-4">
          <Card className="opacity-75">
            <CardHeader>
              <CardTitle className="text-base">Authentication (Preview — Coming Soon)</CardTitle>
              <CardDescription className="text-xs">
               Control who can access your workspace and how
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y">
              <ToggleRow title="Enforce 2FA" description="Require two-factor auth for all team members" defaultChecked disabled />
              <ToggleRow title="SSO (SAML)" description="Allow single sign-on with your identity provider" disabled />
              <ToggleRow title="Session timeout" description="Automatically log out after 30 minutes of inactivity" defaultChecked disabled />
              <ToggleRow title="IP allowlist" description="Restrict access to specific IP ranges" disabled />
            </CardContent>
          </Card>
          <Card className="opacity-75">
            <CardHeader>
              <CardTitle className="text-base">Data Retention (Preview — Coming Soon)</CardTitle>
              <CardDescription className="text-xs">
                How long customer data is kept
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-2">
                <Label>Keep resolved tickets for</Label>
                <Select defaultValue="2y" disabled>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="6m">6 months</SelectItem>
                    <SelectItem value="1y">1 year</SelectItem>
                    <SelectItem value="2y">2 years</SelectItem>
                    <SelectItem value="forever">Indefinitely</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* Team */}
        <TabsContent value="team" className="space-y-4">
          <Card className="opacity-75">
            <CardHeader>
              <CardTitle className="text-base">Team Roles (Preview — Coming Soon)</CardTitle>
              <CardDescription className="text-xs">
                Default permissions for each role
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y">
              <ToggleRow title="Agents can close tickets" description="Allow agents to resolve tickets without approval" defaultChecked disabled />
              <ToggleRow title="Agents can edit KB" description="Allow agents to create and edit knowledge articles" disabled />
              <ToggleRow title="Agents can view analytics" description="Give agents access to the analytics dashboard" disabled />
              <ToggleRow title="Leads can manage workflows" description="Allow leads to create and edit automated workflows" defaultChecked disabled />
            </CardContent>
          </Card>
        </TabsContent>

        {/* Integrations */}
        <TabsContent value="integrations" className="space-y-4">
          <Card className="opacity-75">
            <CardHeader>
              <CardTitle className="text-base">Connected Apps (Preview — Coming Soon)</CardTitle>
              <CardDescription className="text-xs">
                Integrate SupportFlow with your existing tools
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {[
                { name: 'Slack', desc: 'Get ticket notifications in channels', connected: true },
                { name: 'Salesforce', desc: 'Sync customer data bi-directionally', connected: true },
                { name: 'Jira', desc: 'Link tickets to engineering issues', connected: false },
                { name: 'Zapier', desc: 'Connect to 5,000+ apps via triggers', connected: false },
              ].map((i) => (
                <div
                  key={i.name}
                  className="flex items-center justify-between rounded-lg border p-4"
                >
                  <div>
                    <p className="text-sm font-medium">{i.name}</p>
                    <p className="text-xs text-muted-foreground">{i.desc}</p>
                  </div>
                  <Button
                    variant={i.connected ? 'outline' : 'default'}
                    size="sm"
                    disabled
                  >
                    Coming Soon
                  </Button>
                </div>
              ))}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
