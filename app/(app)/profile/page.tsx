'use client';

import * as React from 'react';
import { useState } from 'react';
import { useAuth, getUserInitials } from '@/lib/auth';
import {
  AlertCircle,
  Camera,
  CheckCircle2,
  Mail,
  MapPin,
  Building2,
  Calendar,
  Ticket,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { StatusPill } from '@/components/layout/status-pill';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import {
  formatProfileApiError,
  validateProfileFullName,
} from '@/components/profile/profile-helpers';
import { updateMyProfile } from '@/lib/api/profile';
import { listTickets } from '@/lib/api/tickets';
import type { TicketResponse } from '@/lib/types/tickets';

export default function ProfilePage() {
  const { user, activeWorkspace, refreshProfile } = useAuth();
  const activeWorkspaceId = activeWorkspace?.workspace_id ?? null;

  const [editing, setEditing] = useState(false);
  const [fullNameInput, setFullNameInput] = useState('');
  const [isSaving, setIsSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null);

  const [recentTickets, setRecentTickets] = useState<TicketResponse[]>([]);
  const [ticketsLoading, setTicketsLoading] = useState(false);
  const [ticketsError, setTicketsError] = useState<string | null>(null);
  const ticketsGenRef = React.useRef(0);

  const displayName = user?.full_name?.trim() || user?.email || '—';
  const userInitials = getUserInitials(user?.full_name, user?.email) || '—';
  const roleDisplay = activeWorkspace?.role
    ? activeWorkspace.role.charAt(0).toUpperCase() + activeWorkspace.role.slice(1)
    : 'No active workspace';
  const defaultEmail = user?.email || (user ? 'Not provided' : '—');

  const formattedJoinedDate = user?.created_at
    ? new Date(user.created_at).toLocaleDateString('en-US', {
        year: 'numeric',
        month: 'long',
        day: 'numeric',
      })
    : '—';

  React.useEffect(() => {
    const gen = ++ticketsGenRef.current;

    if (!activeWorkspaceId) {
      Promise.resolve().then(() => {
        if (ticketsGenRef.current !== gen) return;
        setRecentTickets([]);
        setTicketsLoading(false);
        setTicketsError(null);
      });
      return;
    }

    Promise.resolve().then(() => {
      if (ticketsGenRef.current !== gen) return;
      setTicketsLoading(true);
      setTicketsError(null);
    });

    listTickets(activeWorkspaceId, { limit: 5 })
      .then((res) => {
        if (ticketsGenRef.current !== gen) return;
        setRecentTickets(res.items);
        setTicketsLoading(false);
      })
      .catch(() => {
        if (ticketsGenRef.current !== gen) return;
        setTicketsLoading(false);
        setTicketsError('Unable to load recent workspace tickets.');
      });

    return () => {
      ticketsGenRef.current += 1;
    };
  }, [activeWorkspaceId]);

  const handleStartEdit = () => {
    setFullNameInput(user?.full_name ?? '');
    setSaveError(null);
    setSaveSuccess(null);
    setEditing(true);
  };

  const handleCancelEdit = () => {
    setEditing(false);
    setSaveError(null);
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!user || isSaving) return;

    const validation = validateProfileFullName(fullNameInput);
    if (!validation.valid) {
      setSaveError(validation.error);
      setSaveSuccess(null);
      return;
    }

    setIsSaving(true);
    setSaveError(null);
    setSaveSuccess(null);

    try {
      await updateMyProfile({ full_name: validation.full_name });
      await refreshProfile();
      setEditing(false);
      setSaveSuccess('Profile name updated.');
    } catch (err: unknown) {
      setSaveError(formatProfileApiError(err));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Profile"
        description="Manage your personal information and view workspace activity"
      >
        {editing ? (
          <Button variant="outline" size="sm" onClick={handleCancelEdit} disabled={isSaving}>
            Cancel
          </Button>
        ) : (
          <Button size="sm" onClick={handleStartEdit} disabled={!user}>
            Edit profile
          </Button>
        )}
      </PageHeader>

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
                <button
                  type="button"
                  disabled
                  title="Avatar upload (Preview — Coming Soon)"
                  className="absolute bottom-1 right-1 flex h-7 w-7 cursor-not-allowed items-center justify-center rounded-full bg-background opacity-60 shadow-md ring-1 ring-border"
                >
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
              <Button variant="outline" size="sm" disabled title="Preview — Coming Soon">
                <Mail className="mr-2 h-4 w-4" />
                Message (Coming Soon)
              </Button>
              <Button size="sm" disabled title="Preview — Coming Soon">
                Share profile (Coming Soon)
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      <div className="grid gap-4 md:grid-cols-3">
        <Card className="opacity-75">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm font-medium">Personal Stats (Preview — Coming Soon)</CardTitle>
            <CardDescription className="text-xs">
              Individual ticket and response metrics are not yet available.
            </CardDescription>
          </CardHeader>
        </Card>
        <Card className="opacity-75 md:col-span-2">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm font-medium">Achievements (Preview — Coming Soon)</CardTitle>
            <CardDescription className="text-xs">
              Agent milestones and ratings will appear here once metrics tracking is enabled.
            </CardDescription>
          </CardHeader>
        </Card>
      </div>

      <Tabs defaultValue="details">
        <TabsList>
          <TabsTrigger value="details">Personal Information</TabsTrigger>
          <TabsTrigger value="tickets">Recent Workspace Tickets</TabsTrigger>
        </TabsList>

        <TabsContent value="details" className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Personal Information</CardTitle>
              <CardDescription className="text-xs">
                Update your display name. Email and workspace role are managed by your account and workspace admin.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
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

              <form onSubmit={handleSaveProfile} className="space-y-4">
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-2">
                    <Label htmlFor="profile-full-name">Full name</Label>
                    <Input
                      id="profile-full-name"
                      value={editing ? fullNameInput : displayName}
                      onChange={(e) => {
                        setFullNameInput(e.target.value);
                        setSaveError(null);
                      }}
                      disabled={!editing || isSaving}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="profile-email">Email (read-only)</Label>
                    <Input id="profile-email" value={defaultEmail} disabled />
                  </div>
                </div>

                {editing && (
                  <div className="flex justify-end gap-2">
                    <Button type="button" variant="outline" size="sm" onClick={handleCancelEdit} disabled={isSaving}>
                      Cancel
                    </Button>
                    <Button type="submit" size="sm" disabled={isSaving}>
                      {isSaving ? 'Saving...' : 'Save name'}
                    </Button>
                  </div>
                )}
              </form>

              <div className="grid gap-4 pt-2 sm:grid-cols-2 opacity-75">
                <div className="space-y-2">
                  <Label htmlFor="profile-phone">Phone (Preview — Coming Soon)</Label>
                  <Input id="profile-phone" placeholder="Not available" disabled />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="profile-location">Location (Preview — Coming Soon)</Label>
                  <Input id="profile-location" placeholder="Not available" disabled />
                </div>
              </div>

              <div className="space-y-2 opacity-75">
                <Label htmlFor="profile-bio">Bio (Preview — Coming Soon)</Label>
                <Textarea id="profile-bio" rows={3} placeholder="Not available" disabled />
              </div>

              <div className="flex flex-wrap gap-4 pt-2 text-xs text-muted-foreground">
                <span className="flex items-center gap-1.5">
                  <Building2 className="h-3.5 w-3.5" />
                  {activeWorkspace?.workspace_name ?? 'No active workspace'}
                </span>
                <span className="flex items-center gap-1.5">
                  <Calendar className="h-3.5 w-3.5" />
                  Joined {formattedJoinedDate}
                </span>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="tickets">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Recent workspace tickets</CardTitle>
              <CardDescription className="text-xs">
                Latest tickets across {activeWorkspace?.workspace_name ?? 'this workspace'} (workspace-wide, not filtered to your personal assignments).
              </CardDescription>
            </CardHeader>
            <CardContent>
              {!activeWorkspaceId ? (
                <p className="text-xs text-muted-foreground">Select a workspace to view recent tickets.</p>
              ) : ticketsLoading ? (
                <p className="text-xs text-muted-foreground">Loading recent workspace tickets...</p>
              ) : ticketsError ? (
                <p className="text-xs text-destructive">{ticketsError}</p>
              ) : recentTickets.length === 0 ? (
                <p className="text-xs text-muted-foreground">No tickets found in this workspace.</p>
              ) : (
                <ul className="divide-y">
                  {recentTickets.map((t) => (
                    <li key={t.id} className="flex items-center justify-between py-2.5 text-sm">
                      <div className="flex items-center gap-2">
                        <Ticket className="h-4 w-4 text-muted-foreground" />
                        <span className="font-medium">{t.subject}</span>
                      </div>
                      <span className="text-xs text-muted-foreground capitalize">{t.status}</span>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
