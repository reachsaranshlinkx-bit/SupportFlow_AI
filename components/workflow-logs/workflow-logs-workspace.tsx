
'use client';

import * as React from 'react';
import {
    Activity,
    CalendarDays,
    CheckCircle2,
    Clock,
    Download,
    Filter,
    Loader2,
    Search,
    Workflow,
    XCircle,
} from 'lucide-react';
import {
    Area,
    AreaChart,
    CartesianGrid,
    ResponsiveContainer,
    Tooltip,
    XAxis,
    YAxis,
} from 'recharts';

import { PageHeader } from '@/components/layout/page-header';
import { StatusPill, statusTone } from '@/components/layout/status-pill';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';

import {
    filterWorkflowExecutions,
    getAllWorkflowExecutions,
    getWorkflowExecutionMetrics,
} from '@/lib/demo/workflow-helpers';

import type {
    WorkflowExecutionRecord,
    WorkflowRunStatus,
} from '@/lib/demo/workflow-types';

import { WorkflowExecutionDetail } from './workflow-execution-detail';

const tooltipStyle = {
    backgroundColor: 'hsl(var(--popover))',
    border: '1px solid hsl(var(--border))',
    borderRadius: '8px',
    fontSize: '12px',
};

function formatDuration(durationMs: number | null): string {
    if (durationMs === null) return 'In progress';
    if (durationMs < 1000) return `${durationMs} ms`;
    return `${(durationMs / 1000).toFixed(2)} s`;
}

function formatTimestamp(timestamp: string): string {
    const date = new Date(timestamp);

    if (Number.isNaN(date.getTime())) return timestamp;

    return `${date.toISOString().slice(0, 16).replace('T', ' ')} UTC`;
}

export function WorkflowLogsWorkspace() {
    const allExecutions = React.useMemo(
        () => getAllWorkflowExecutions(),
        []
    );

    const metrics = React.useMemo(
        () => getWorkflowExecutionMetrics(allExecutions),
        [allExecutions]
    );

    const [searchQuery, setSearchQuery] = React.useState('');
    const [status, setStatus] = React.useState<
        WorkflowRunStatus | 'all'
    >('all');
    const [dateFrom, setDateFrom] = React.useState('');
    const [dateTo, setDateTo] = React.useState('');

    const [selectedExecution, setSelectedExecution] =
        React.useState<WorkflowExecutionRecord | null>(null);

    const filteredExecutions = React.useMemo(
        () =>
            filterWorkflowExecutions({
                searchQuery,
                status,
                dateFrom: dateFrom || undefined,
                dateTo: dateTo || undefined,
            }),
        [searchQuery, status, dateFrom, dateTo]
    );

    const executionVolume = React.useMemo(() => {
        const counts = new Map<string, number>();

        for (const execution of allExecutions) {
            const hour = `${String(
                new Date(execution.startedAt).getUTCHours()
            ).padStart(2, '0')}:00`;

            counts.set(hour, (counts.get(hour) ?? 0) + 1);
        }

        return Array.from(counts.entries())
            .sort(([a], [b]) => a.localeCompare(b))
            .map(([hour, runs]) => ({ hour, runs }));
    }, [allExecutions]);

    const clearFilters = () => {
        setSearchQuery('');
        setStatus('all');
        setDateFrom('');
        setDateTo('');
    };

    const handleExport = () => {
        const headers = [
            'Run ID',
            'Workflow',
            'Trigger',
            'Status',
            'Started At',
            'Completed At',
            'Duration (ms)',
            'Steps',
            'Initiated By',
            'Related Ticket',
            'Related Order',
            'Error Summary',
        ];

        const escapeCsv = (value: string | number | null | undefined) =>
            `"${String(value ?? '').replace(/"/g, '""')}"`;

        const rows = filteredExecutions.map((execution) => [
            execution.id,
            execution.workflow,
            execution.trigger,
            execution.status,
            execution.startedAt,
            execution.completedAt,
            execution.durationMs,
            execution.steps.length,
            execution.initiatedBy,
            execution.relatedTicketId,
            execution.relatedOrderId,
            execution.errorSummary,
        ]);

        const csv = [
            headers.map(escapeCsv).join(','),
            ...rows.map((row) => row.map(escapeCsv).join(',')),
        ].join('\r\n');

        const blob = new Blob(['\uFEFF', csv], {
            type: 'text/csv;charset=utf-8;',
        });

        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');

        link.href = url;
        link.download = `supportflow-workflow-logs-${new Date()
            .toISOString()
            .slice(0, 10)}.csv`;

        document.body.appendChild(link);
        link.click();
        link.remove();

        URL.revokeObjectURL(url);
    };

    const metricCards = [
        {
            label: 'Total Runs',
            value: metrics.totalRuns,
            description: 'Recorded demo executions',
            icon: Workflow,
            color: 'text-primary',
        },
        {
            label: 'Successful',
            value: metrics.successfulRuns,
            description: 'Completed successfully',
            icon: CheckCircle2,
            color: 'text-success',
        },
        {
            label: 'Failed',
            value: metrics.failedRuns,
            description: 'Failed executions',
            icon: XCircle,
            color: 'text-destructive',
        },
        {
            label: 'Running',
            value: metrics.runningRuns,
            description: 'Still in progress',
            icon: Loader2,
            color: 'text-warning',
        },
        {
            label: 'Avg Duration',
            value: `${metrics.averageDurationMs} ms`,
            description: `${metrics.successRate}% success rate`,
            icon: Clock,
            color: 'text-info',
        },
    ];

    return (
        <div className="space-y-6">
            <PageHeader
                title="Workflow Logs"
                description="Monitor automated workflow executions, inspect individual runs, and investigate execution outcomes."
            >
                <div className="flex flex-wrap items-center gap-2">
                    <Badge
                        variant="outline"
                        className="border-primary/30 bg-primary/5 text-primary"
                    >
                        Synthetic Demo Data
                    </Badge>

                    <Button
                        size="sm"
                        variant="outline"
                        onClick={handleExport}
                        disabled={filteredExecutions.length === 0}
                    >
                        <Download className="mr-2 h-4 w-4" />
                        Export CSV
                    </Button>
                </div>
            </PageHeader>

            {/* Execution metrics */}
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
                {metricCards.map((metric) => {
                    const Icon = metric.icon;

                    return (
                        <Card key={metric.label}>
                            <CardContent className="p-4">
                                <div className="flex items-center justify-between gap-2">
                                    <p className="text-xs text-muted-foreground">
                                        {metric.label}
                                    </p>

                                    <Icon
                                        className={`h-4 w-4 ${metric.color}`}
                                    />
                                </div>

                                <p className="mt-3 text-2xl font-semibold tabular-nums">
                                    {metric.value}
                                </p>

                                <p className="mt-1 text-xs text-muted-foreground">
                                    {metric.description}
                                </p>
                            </CardContent>
                        </Card>
                    );
                })}
            </div>

            {/* Execution volume */}
            <Card>
                <CardHeader className="flex-row items-center justify-between space-y-0">
                    <div>
                        <CardTitle className="text-base">
                            Execution Volume
                        </CardTitle>

                        <CardDescription className="text-xs">
                            Hourly distribution from the available synthetic execution records (UTC)
                        </CardDescription>
                    </div>

                    <Activity className="h-5 w-5 text-primary" />
                </CardHeader>

                <CardContent>
                    <div className="h-[200px] w-full">
                        <ResponsiveContainer width="100%" height="100%">
                            <AreaChart
                                data={executionVolume}
                                margin={{ left: -20, right: 8, top: 8, bottom: 0 }}
                            >
                                <defs>
                                    <linearGradient
                                        id="workflowRunsGradient"
                                        x1="0"
                                        y1="0"
                                        x2="0"
                                        y2="1"
                                    >
                                        <stop
                                            offset="0%"
                                            stopColor="hsl(var(--chart-1))"
                                            stopOpacity={0.3}
                                        />

                                        <stop
                                            offset="100%"
                                            stopColor="hsl(var(--chart-1))"
                                            stopOpacity={0}
                                        />
                                    </linearGradient>
                                </defs>

                                <CartesianGrid
                                    strokeDasharray="3 3"
                                    stroke="hsl(var(--border))"
                                    vertical={false}
                                />

                                <XAxis
                                    dataKey="hour"
                                    stroke="hsl(var(--muted-foreground))"
                                    fontSize={11}
                                    tickLine={false}
                                    axisLine={false}
                                />

                                <YAxis
                                    allowDecimals={false}
                                    stroke="hsl(var(--muted-foreground))"
                                    fontSize={11}
                                    tickLine={false}
                                    axisLine={false}
                                />

                                <Tooltip contentStyle={tooltipStyle} />

                                <Area
                                    type="monotone"
                                    dataKey="runs"
                                    name="Runs"
                                    stroke="hsl(var(--chart-1))"
                                    strokeWidth={2}
                                    fill="url(#workflowRunsGradient)"
                                />
                            </AreaChart>
                        </ResponsiveContainer>
                    </div>
                </CardContent>
            </Card>

            {/* Search and filters */}
            <Card>
                <CardContent className="space-y-4 p-4">
                    <div className="flex flex-col gap-3 lg:flex-row">
                        <div className="relative flex-1">
                            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />

                            <Input
                                value={searchQuery}
                                onChange={(event) => setSearchQuery(event.target.value)}
                                placeholder="Search by Run ID, workflow, trigger, ticket..."
                                className="h-10 pl-9"
                            />
                        </div>

                        <div className="flex flex-wrap gap-2">
                            <div className="flex items-center gap-2">
                                <Filter className="h-4 w-4 text-muted-foreground" />

                                <select
                                    aria-label="Filter by execution status"
                                    value={status}
                                    onChange={(event) =>
                                        setStatus(
                                            event.target.value as WorkflowRunStatus | 'all'
                                        )
                                    }
                                    className="h-10 rounded-md border border-input bg-background px-3 text-sm"
                                >
                                    <option value="all">All statuses</option>
                                    <option value="success">Success</option>
                                    <option value="failed">Failed</option>
                                    <option value="running">Running</option>
                                </select>
                            </div>

                            <div className="flex items-center gap-2">
                                <CalendarDays className="h-4 w-4 text-muted-foreground" />

                                <Input
                                    aria-label="Filter executions from date"
                                    type="date"
                                    value={dateFrom}
                                    onChange={(event) => setDateFrom(event.target.value)}
                                    className="h-10 w-[145px]"
                                />

                                <span className="text-xs text-muted-foreground">to</span>

                                <Input
                                    aria-label="Filter executions to date"
                                    type="date"
                                    value={dateTo}
                                    onChange={(event) => setDateTo(event.target.value)}
                                    className="h-10 w-[145px]"
                                />
                            </div>
                        </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-3">
                        <p className="text-xs text-muted-foreground">
                            Showing{' '}
                            <strong className="text-foreground">
                                {filteredExecutions.length}
                            </strong>{' '}
                            of {allExecutions.length} executions
                        </p>

                        <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={clearFilters}
                        >
                            Clear filters
                        </Button>
                    </div>
                </CardContent>
            </Card>

            {/* Execution history */}
            <Card className="overflow-hidden">
                <CardHeader className="border-b bg-muted/20">
                    <div className="flex items-center justify-between gap-2">
                        <div>
                            <CardTitle className="text-base">
                                Execution History
                            </CardTitle>

                            <CardDescription className="text-xs">
                                Select a run ID to inspect its execution details and event timeline.
                            </CardDescription>
                        </div>

                        <Badge variant="outline">
                            {filteredExecutions.length} runs
                        </Badge>
                    </div>
                </CardHeader>

                {filteredExecutions.length === 0 ? (
                    <div className="p-10 text-center">
                        <Search className="mx-auto mb-3 h-8 w-8 text-muted-foreground" />

                        <h3 className="text-sm font-semibold">
                            No matching executions
                        </h3>

                        <p className="mt-1 text-xs text-muted-foreground">
                            Try changing your search or filters.
                        </p>

                        <Button
                            variant="outline"
                            size="sm"
                            className="mt-4"
                            onClick={clearFilters}
                        >
                            Clear filters
                        </Button>
                    </div>
                ) : (
                    <div className="overflow-x-auto">
                        <table className="w-full min-w-[700px] text-sm">
                            <thead className="border-b bg-muted/30">
                                <tr className="text-left text-xs text-muted-foreground">
                                    <th className="px-4 py-3 font-medium">Run ID</th>
                                    <th className="px-4 py-3 font-medium">Workflow</th>
                                    <th className="hidden px-4 py-3 font-medium md:table-cell">
                                        Trigger
                                    </th>
                                    <th className="px-4 py-3 font-medium">Status</th>
                                    <th className="hidden px-4 py-3 font-medium lg:table-cell">
                                        Steps
                                    </th>
                                    <th className="px-4 py-3 font-medium">Duration</th>
                                    <th className="px-4 py-3 font-medium">Started At (UTC)</th>
                                </tr>
                            </thead>

                            <tbody className="divide-y">
                                {filteredExecutions.map((execution) => (
                                    <tr
                                        key={execution.id}
                                        className="transition-colors hover:bg-accent/30"
                                    >
                                        <td className="px-4 py-3">
                                            <Button
                                                variant="link"
                                                size="sm"
                                                className="h-auto p-0 font-mono text-xs"
                                                onClick={() => setSelectedExecution(execution)}
                                            >
                                                {execution.id}
                                            </Button>
                                        </td>

                                        <td className="px-4 py-3">
                                            <div className="max-w-[220px]">
                                                <p className="font-medium">
                                                    {execution.workflow}
                                                </p>

                                                <p className="mt-1 text-[11px] text-muted-foreground">
                                                    {execution.initiatedBy}
                                                </p>
                                            </div>
                                        </td>

                                        <td className="hidden max-w-[220px] px-4 py-3 text-xs text-muted-foreground md:table-cell">
                                            {execution.trigger}
                                        </td>

                                        <td className="px-4 py-3">
                                            <StatusPill
                                                tone={statusTone(execution.status)}
                                                dot
                                            >
                                                {execution.status}
                                            </StatusPill>
                                        </td>

                                        <td className="hidden px-4 py-3 text-xs text-muted-foreground lg:table-cell">
                                            {execution.steps.length}
                                        </td>

                                        <td className="px-4 py-3 whitespace-nowrap text-xs text-muted-foreground">
                                            {formatDuration(execution.durationMs)}
                                        </td>

                                        <td className="px-4 py-3 whitespace-nowrap font-mono text-[11px] text-muted-foreground">
                                            {formatTimestamp(execution.startedAt)}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </Card>

            <WorkflowExecutionDetail
                execution={selectedExecution}
                open={selectedExecution !== null}
                onOpenChange={(open) => {
                    if (!open) setSelectedExecution(null);
                }}
            />
        </div>
    );
}
