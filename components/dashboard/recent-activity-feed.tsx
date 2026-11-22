
import {
    BookOpen,
    MessageSquare,
    Ticket,
    Workflow,
    Activity as ActivityIcon,
} from 'lucide-react';

import type { LucideIcon } from 'lucide-react';

import {
    Card,
    CardContent,
    CardDescription,
    CardHeader,
    CardTitle,
} from '@/components/ui/card';

import { Badge } from '@/components/ui/badge';

import {
    recentActivity,
    type Activity,
} from '@/lib/mock-data';

const activityConfig: Record<
    Activity['type'],
    {
        label: string;
        icon: LucideIcon;
        color: string;
    }
> = {
    ticket: {
        label: 'Ticket',
        icon: Ticket,
        color: 'text-primary bg-primary/10',
    },
    chat: {
        label: 'Conversation',
        icon: MessageSquare,
        color: 'text-info bg-info/10',
    },
    workflow: {
        label: 'Workflow',
        icon: Workflow,
        color: 'text-ai bg-ai/10',
    },
    kb: {
        label: 'Knowledge Base',
        icon: BookOpen,
        color: 'text-success bg-success/10',
    },
};

export function RecentActivityFeed() {
    return (
        <Card>
            <CardHeader className="flex-row items-center justify-between gap-3">
                <div>
                    <CardTitle className="flex items-center gap-2 text-base">
                        <ActivityIcon className="h-4 w-4 text-primary" />
                        Recent Activity
                    </CardTitle>

                    <CardDescription className="mt-1 text-xs">
                        Latest recorded actions across the support workspace
                    </CardDescription>
                </div>

                <Badge variant="outline">
                    {recentActivity.length} updates
                </Badge>
            </CardHeader>

            <CardContent>
                {recentActivity.length === 0 ? (
                    <div className="py-8 text-center">
                        <ActivityIcon className="mx-auto mb-2 h-7 w-7 text-muted-foreground" />
                        <p className="text-sm font-medium">
                            No recent activity
                        </p>
                        <p className="mt-1 text-xs text-muted-foreground">
                            Activity updates will appear here.
                        </p>
                    </div>
                ) : (
                    <div className="divide-y divide-border/60">
                        {recentActivity.map((item) => {
                            const config = activityConfig[item.type];
                            const Icon = config.icon;

                            return (
                                <div
                                    key={item.id}
                                    className="flex flex-wrap items-center gap-3 py-3 first:pt-0 last:pb-0"
                                >
                                    <div
                                        className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full ${config.color}`}
                                        aria-hidden="true"
                                    >
                                        <Icon className="h-4 w-4" />
                                    </div>

                                    <div className="min-w-0 flex-1">
                                        <div className="flex flex-wrap items-center gap-2">
                                            <span className="text-sm font-semibold">
                                                {item.actor}
                                            </span>

                                            <Badge
                                                variant="secondary"
                                                className="text-[10px]"
                                            >
                                                {config.label}
                                            </Badge>
                                        </div>

                                        <p className="mt-1 text-sm text-muted-foreground">
                                            {item.action}{' '}
                                            <span className="font-medium text-foreground">
                                                {item.target}
                                            </span>
                                        </p>
                                    </div>

                                    <time className="shrink-0 text-xs text-muted-foreground">
                                        {item.time}
                                    </time>
                                </div>
                            );
                        })}
                    </div>
                )}
            </CardContent>
        </Card>
    );
}
