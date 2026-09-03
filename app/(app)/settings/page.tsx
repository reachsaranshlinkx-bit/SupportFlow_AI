'use client';

import { useState } from 'react';
import {
  Settings as SettingsIcon,
  Bot,
  Bell,
  Shield,
  Users,
  Webhook,
  Save,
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

function ToggleRow({
  title,
  description,
  defaultChecked,
}: {
  title: string;
  description: string;
  defaultChecked?: boolean;
}) {
  const [on, setOn] = useState(defaultChecked ?? false);
  return (
    <div className="flex items-center justify-between gap-4 py-3">
      <div className="space-y-0.5">
        <p className="text-sm font-medium">{title}</p>
        <p className="text-xs text-muted-foreground">{description}</p>
      </div>
      <Switch checked={on} onCheckedChange={setOn} />
    </div>
  );
}

export default function SettingsPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings"
        description="Manage your workspace, AI, notifications, and security"
      >
        <Button size="sm">
          <Save className="mr-2 h-4 w-4" />
          Save changes
        </Button>
      </PageHeader>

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
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label htmlFor="ws-name">Workspace name</Label>
                  <Input id="ws-name" defaultValue="SupportFlow AI" />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="ws-url">Workspace URL</Label>
                  <Input id="ws-url" defaultValue="supportflow.ai/help" />
                </div>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label>Default timezone</Label>
                  <Select defaultValue="utc">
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
                  <Select defaultValue="en">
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
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">Branding</CardTitle>
              <CardDescription className="text-xs">
                Customize how the help center looks to customers
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-1 divide-y">
              <ToggleRow title="Custom domain" description="Serve your help center from help.yourcompany.com" defaultChecked />
              <ToggleRow title="White-label UI" description="Remove SupportFlow branding from customer-facing pages" />
              <ToggleRow title="Dark mode for portal" description="Let customers switch to a dark theme" defaultChecked />
            </CardContent>
          </Card>
        </TabsContent>

        {/* AI */}
        <TabsContent value="ai" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">AI Assistant</CardTitle>
              <CardDescription className="text-xs">
                Configure how the AI behaves and what it can do
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="ai-tone">Reply tone</Label>
                <Select defaultValue="friendly">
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
                  defaultValue="Always greet the customer by name. Reference the ticket ID. Offer a single clear next step. Never promise refunds without agent approval."
                />
              </div>
              <Separator />
              <div className="divide-y">
                <ToggleRow title="Auto-draft replies" description="AI drafts a suggested reply for every new ticket" defaultChecked />
                <ToggleRow title="Sentiment detection" description="Flag negative conversations for escalation" defaultChecked />
                <ToggleRow title="Auto-resolve low-confidence" description="AI can resolve tickets it is 95%+ confident about" />
                <ToggleRow title="Knowledge auto-indexing" description="Automatically index new KB articles for AI search" defaultChecked />
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* Notifications */}
        <TabsContent value="notifications" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Email Notifications</CardTitle>
              <CardDescription className="text-xs">
                Choose what triggers an email to your team
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y">
              <ToggleRow title="New ticket assigned" description="Email the agent when a ticket is assigned to them" defaultChecked />
              <ToggleRow title="Escalation alerts" description="Email leads when a ticket is escalated" defaultChecked />
              <ToggleRow title="SLA breach warnings" description="Email 1 hour before an SLA is about to breach" defaultChecked />
              <ToggleRow title="Daily summary" description="A digest of yesterday's activity at 9:00 AM" />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-base">In-App Notifications</CardTitle>
              <CardDescription className="text-xs">
                Real-time alerts inside the dashboard
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y">
              <ToggleRow title="Mentions" description="When someone @-mentions you in a ticket" defaultChecked />
              <ToggleRow title="AI completions" description="When the AI finishes drafting a reply" defaultChecked />
              <ToggleRow title="Workflow failures" description="When an automated workflow fails" defaultChecked />
            </CardContent>
          </Card>
        </TabsContent>

        {/* Security */}
        <TabsContent value="security" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Authentication</CardTitle>
              <CardDescription className="text-xs">
               Control who can access your workspace and how
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y">
              <ToggleRow title="Enforce 2FA" description="Require two-factor auth for all team members" defaultChecked />
              <ToggleRow title="SSO (SAML)" description="Allow single sign-on with your identity provider" />
              <ToggleRow title="Session timeout" description="Automatically log out after 30 minutes of inactivity" defaultChecked />
              <ToggleRow title="IP allowlist" description="Restrict access to specific IP ranges" />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Data Retention</CardTitle>
              <CardDescription className="text-xs">
                How long customer data is kept
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-2">
                <Label>Keep resolved tickets for</Label>
                <Select defaultValue="2y">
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
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Team Roles</CardTitle>
              <CardDescription className="text-xs">
                Default permissions for each role
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y">
              <ToggleRow title="Agents can close tickets" description="Allow agents to resolve tickets without approval" defaultChecked />
              <ToggleRow title="Agents can edit KB" description="Allow agents to create and edit knowledge articles" />
              <ToggleRow title="Agents can view analytics" description="Give agents access to the analytics dashboard" />
              <ToggleRow title="Leads can manage workflows" description="Allow leads to create and edit automated workflows" defaultChecked />
            </CardContent>
          </Card>
        </TabsContent>

        {/* Integrations */}
        <TabsContent value="integrations" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Connected Apps</CardTitle>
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
                  >
                    {i.connected ? 'Connected' : 'Connect'}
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
