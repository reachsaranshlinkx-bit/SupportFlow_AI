'use client';

import { useState } from 'react';
import { useAuth, getUserInitials } from '@/lib/auth';
import {
  Camera,
  Mail,
  Phone,
  MapPin,
  Building2,
  Calendar,
  Star,
  Ticket,
  CheckCircle2,
  Clock,
  Award,
  TrendingUp,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Separator } from '@/components/ui/separator';
import { StatCard } from '@/components/layout/stat-card';
import { StatusPill } from '@/components/layout/status-pill';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';

const achievements = [
  { icon: Star, label: 'Top Responder', desc: 'Most tickets resolved in July', color: 'text-warning' },
  { icon: Award, label: '5-Star Streak', desc: '30 consecutive 5-star ratings', color: 'text-success' },
  { icon: TrendingUp, label: 'Speed Demon', desc: 'Sub-2m average response', color: 'text-info' },
];

const recentTickets = [
  { id: 'TKT-3421', subject: 'Billing discrepancy on invoice', status: 'open', time: '2m ago' },
  { id: 'TKT-3418', subject: 'Login fails after enabling 2FA', status: 'escalated', time: '1h ago' },
  { id: 'TKT-3415', subject: 'How to set up custom SLA policies?', status: 'resolved', time: '6h ago' },
  { id: 'TKT-3410', subject: 'Export failed for large dataset', status: 'resolved', time: '1d ago' },
];

export default function ProfilePage() {
  const [editing, setEditing] = useState(false);
  const { user, activeWorkspace } = useAuth();

  const displayName = user?.full_name?.trim() || user?.email || '—';
  const userInitials = getUserInitials(user?.full_name, user?.email) || '—';
  const roleDisplay = activeWorkspace?.role
    ? activeWorkspace.role.charAt(0).toUpperCase() + activeWorkspace.role.slice(1)
    : 'No active workspace';

  const fullName = user?.full_name?.trim() ?? '';
  const nameParts = fullName ? fullName.split(/\s+/).filter(Boolean) : [];
  const defaultFirstName = nameParts.length > 0 ? nameParts[0] : (user ? 'Not provided' : '—');
  const defaultLastName = nameParts.length > 1 ? nameParts.slice(1).join(' ') : (user ? (nameParts.length === 1 ? '—' : 'Not provided') : '—');
  const defaultEmail = user?.email || (user ? 'Not provided' : '—');

  const formattedJoinedDate = user?.created_at
    ? new Date(user.created_at).toLocaleDateString('en-US', {
        year: 'numeric',
        month: 'long',
        day: 'numeric',
      })
    : '—';

  return (
    <div className="space-y-6">
      <PageHeader
        title="Profile"
        description="Manage your personal information and preferences"
      >
        <Button
          variant={editing ? 'outline' : 'default'}
          size="sm"
          onClick={() => setEditing((e) => !e)}
        >
          {editing ? 'Cancel' : 'Edit profile'}
        </Button>
      </PageHeader>

      {/* Profile header card */}
      <Card className="overflow-hidden">
        <div className="h-28 bg-gradient-to-r from-primary/20 via-info/15 to-primary/10" />
        <CardContent className="relative -mt-12 p-6">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
            <div className="flex items-end gap-4">
              <div className="relative">
                <Avatar className="h-24 w-24 ring-4 ring-background">
                  <AvatarFallback className="bg-primary text-primary-foreground text-2xl font-semibold">
                    {userInitials}
                  </AvatarFallback>
                </Avatar>
                <button className="absolute bottom-1 right-1 flex h-7 w-7 items-center justify-center rounded-full bg-background shadow-md ring-1 ring-border transition-colors hover:bg-accent">
                  <Camera className="h-3.5 w-3.5" />
                </button>
              </div>
              <div className="pb-2">
                <h2 className="text-xl font-semibold">{displayName}</h2>
                <p className="text-sm text-muted-foreground">{roleDisplay}</p>
                <div className="mt-1.5 flex items-center gap-2">
                  <StatusPill tone="success" dot>Online</StatusPill>
                  <span className="flex items-center gap-1 text-xs text-muted-foreground">
                    <MapPin className="h-3 w-3" />
                    {activeWorkspace?.workspace_name ? activeWorkspace.workspace_name : 'No active workspace'}
                  </span>
                </div>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Button variant="outline" size="sm">
                <Mail className="mr-2 h-4 w-4" />
                Message
              </Button>
              <Button size="sm">Share profile</Button>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Stats */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Tickets Resolved" value="1,842" delta="this month: 182" deltaType="up" icon={Ticket} iconColor="text-info" />
        <StatCard label="Avg CSAT" value="4.9/5" delta="top 5%" deltaType="up" icon={Star} iconColor="text-warning" />
        <StatCard label="Avg Response" value="1.8m" delta="22% faster" deltaType="up" icon={Clock} iconColor="text-success" />
        <StatCard label="Resolution Rate" value="94%" delta="3%" deltaType="up" icon={CheckCircle2} iconColor="text-primary" />
      </div>

      <Tabs defaultValue="info">
        <TabsList>
          <TabsTrigger value="info">Personal Info</TabsTrigger>
          <TabsTrigger value="activity">Activity</TabsTrigger>
          <TabsTrigger value="achievements">Achievements</TabsTrigger>
        </TabsList>

        {/* Personal Info */}
        <TabsContent value="info" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Contact Information</CardTitle>
              <CardDescription className="text-xs">
                Update your personal contact details
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label htmlFor="first">First name</Label>
                  <Input key={`${user?.id ?? 'guest'}-first`} id="first" defaultValue={defaultFirstName} disabled={!editing} />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="last">Last name</Label>
                  <Input key={`${user?.id ?? 'guest'}-last`} id="last" defaultValue={defaultLastName} disabled={!editing} />
                </div>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label htmlFor="email">Email</Label>
                  <div className="relative">
                    <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                    <Input key={`${user?.id ?? 'guest'}-email`} id="email" className="pl-9" defaultValue={defaultEmail} disabled={!editing} />
                  </div>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="phone">Phone</Label>
                  <div className="relative">
                    <Phone className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                    <Input id="phone" className="pl-9" defaultValue="—" disabled={!editing} />
                  </div>
                </div>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label htmlFor="role">Role</Label>
                  <Input key={`${user?.id ?? 'guest'}-role`} id="role" defaultValue={roleDisplay} disabled={!editing} />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="dept">Department</Label>
                  <div className="relative">
                    <Building2 className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                    <Input id="dept" className="pl-9" defaultValue={activeWorkspace?.workspace_name ? `${activeWorkspace.workspace_name} Support` : '—'} disabled={!editing} />
                  </div>
                </div>
              </div>
              <div className="space-y-2">
                <Label htmlFor="bio">Bio</Label>
                <Textarea
                  id="bio"
                  rows={3}
                  disabled={!editing}
                  defaultValue="—"
                />
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* Activity */}
        <TabsContent value="activity" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Recent Tickets</CardTitle>
              <CardDescription className="text-xs">  Tickets you&apos;ve worked on recently </CardDescription>
            </CardHeader>
            <CardContent className="p-0">
              <div className="divide-y">
                {recentTickets.map((t) => (
                  <div
                    key={t.id}
                    className="flex items-center justify-between px-6 py-3 transition-colors hover:bg-accent/40"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium">{t.subject}</p>
                      <p className="text-xs text-muted-foreground">
                        {t.id} · {t.time}
                      </p>
                    </div>
                    <StatusPill
                      tone={
                        t.status === 'resolved'
                          ? 'success'
                          : t.status === 'escalated'
                            ? 'destructive'
                            : 'info'
                      }
                      dot
                    >
                      {t.status}
                    </StatusPill>
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* Achievements */}
        <TabsContent value="achievements" className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            {achievements.map((a) => (
              <Card key={a.label} className="text-center">
                <CardContent className="pt-6">
                  <div className={`mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-muted ${a.color}`}>
                    <a.icon className="h-7 w-7" />
                  </div>
                  <p className="mt-3 text-sm font-medium">{a.label}</p>
                  <p className="mt-1 text-xs text-muted-foreground">{a.desc}</p>
                </CardContent>
              </Card>
            ))}
          </div>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">Member Since</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="flex items-center gap-3 text-sm">
                <Calendar className="h-4 w-4 text-muted-foreground" />
                <span>
                  {user?.created_at ? `Joined SupportFlow on ${formattedJoinedDate}` : 'Join date not available'}
                </span>
                <Separator orientation="vertical" className="h-4" />
                <span className="text-muted-foreground">
                  {activeWorkspace?.workspace_name ? `Workspace: ${activeWorkspace.workspace_name}` : 'No active workspace'}
                </span>
              </div>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
