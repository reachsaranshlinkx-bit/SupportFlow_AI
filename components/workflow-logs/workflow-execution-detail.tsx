
'use client';

import * as React from 'react';
import {
    CheckCircle2,
    Circle,
    Clock,
    Loader2,
    Package,
    Ticket,
    Workflow,
    XCircle,
    SkipForward,
} from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
} from '@/components/ui/dialog';

import type {
    WorkflowExecutionRecord,
    WorkflowRunStatus,
    WorkflowStepStatus,
} from '@/lib/demo/workflow-types';

interface WorkflowExecutionDetailProps {
    execution: WorkflowExecutionRecord | null;
    open: boolean;
    onOpenChange: (open: boolean) => void;
}

const runStatusStyles: Record<WorkflowRunStatus, string> = {
    success: 'border-success/40 bg-success/10 text-success',
    failed: 'border-destructive/40 bg-destructive/10 text-destructive',
    running: 'border-warning/40 bg-warning/10 text-warning',
};

const stepStatusStyles: Record<WorkflowStepStatus, string> = {
    success: 'text-success',
    failed: 'text-destructive',
    running: 'text-warning',
    skipped: 'text-muted-foreground',
};

const stepStatusIcons = {
    success: CheckCircle2,
    failed: XCircle,
    running: Loader2,
    skipped: SkipForward,
};

function formatTimestamp(value: string | null): string {
    if (!value) return 'In progress';

    const date = new Date(value);

    if (Number.isNaN(date.getTime())) {
        return value;
    }

    return `${date.toISOString().slice(0, 19).replace('T', ' ')} UTC`;
}

function formatDuration(durationMs: number | null): string {
    if (durationMs === null) return 'In progress';

    if (durationMs < 1000) {
        return `${durationMs} ms`;
    }

    return `${(durationMs / 1000).toFixed(2)} s`;
}

export function WorkflowExecutionDetail({
    execution,
    open,
    onOpenChange,
}: WorkflowExecutionDetailProps) {
    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent className="max-h-[85vh] max-w-3xl overflow-y-auto">
                {!execution ? (
                    <DialogHeader>
                        <DialogTitle>Execution details</DialogTitle>
                        <DialogDescription>
                            No workflow execution is currently selected.
                        </DialogDescription>
                    </DialogHeader>
                ) : (
                    <>
                        <DialogHeader className="space-y-3 pr-6 text-left">
                            <div className="flex flex-wrap items-center gap-2">
                                <span className="font-mono text-sm font-semibold text-primary">
                                    {execution.id}
                                </span>

                                <Badge
                                    variant="outline"
                                    className={runStatusStyles[execution.status]}
                                >
                                    {execution.status.toUpperCase()}
                                </Badge>

                                <Badge variant="outline">
                                    Synthetic Demo
                                </Badge>
                            </div>

                            <DialogTitle className="text-xl">
                                {execution.workflow}
                            </DialogTitle>

                            <DialogDescription>
                                Detailed execution history and step-by-step results.
                            </DialogDescription>
                        </DialogHeader>

                        <div className="space-y-6">
                            {/* Execution summary */}
                            <section className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                                <div className="rounded-lg border bg-muted/20 p-3">
                                    <div className="mb-2 flex items-center gap-2 text-xs text-muted-foreground">
                                        <Workflow className="h-4 w-4" />
                                        Trigger
                                    </div>
                                    <p className="text-sm font-medium">
                                        {execution.trigger}
                                    </p>
                                </div>

                                <div className="rounded-lg border bg-muted/20 p-3">
                                    <div className="mb-2 flex items-center gap-2 text-xs text-muted-foreground">
                                        <Clock className="h-4 w-4" />
                                        Duration
                                    </div>
                                    <p className="text-sm font-medium">
                                        {formatDuration(execution.durationMs)}
                                    </p>
                                </div>

                                <div className="rounded-lg border bg-muted/20 p-3">
                                    <div className="mb-2 text-xs text-muted-foreground">
                                        Started at
                                    </div>
                                    <p className="text-sm font-medium">
                                        {formatTimestamp(execution.startedAt)}
                                    </p>
                                </div>

                                <div className="rounded-lg border bg-muted/20 p-3">
                                    <div className="mb-2 text-xs text-muted-foreground">
                                        Completed at
                                    </div>
                                    <p className="text-sm font-medium">
                                        {formatTimestamp(execution.completedAt)}
                                    </p>
                                </div>

                                <div className="rounded-lg border bg-muted/20 p-3">
                                    <div className="mb-2 text-xs text-muted-foreground">
                                        Initiated by
                                    </div>
                                    <p className="text-sm font-medium">
                                        {execution.initiatedBy}
                                    </p>
                                </div>

                                <div className="rounded-lg border bg-muted/20 p-3">
                                    <div className="mb-2 text-xs text-muted-foreground">
                                        Total steps
                                    </div>
                                    <p className="text-sm font-medium">
                                        {execution.steps.length}
                                    </p>
                                </div>
                            </section>

                            {/* Related records */}
                            {(execution.relatedTicketId || execution.relatedOrderId) && (
                                <section className="space-y-2">
                                    <h3 className="text-sm font-semibold">
                                        Related records
                                    </h3>

                                    <div className="flex flex-wrap gap-2">
                                        {execution.relatedTicketId && (
                                            <Badge variant="outline" className="gap-1.5">
                                                <Ticket className="h-3.5 w-3.5" />
                                                {execution.relatedTicketId}
                                            </Badge>
                                        )}

                                        {execution.relatedOrderId && (
                                            <Badge variant="outline" className="gap-1.5">
                                                <Package className="h-3.5 w-3.5" />
                                                {execution.relatedOrderId}
                                            </Badge>
                                        )}
                                    </div>
                                </section>
                            )}

                            {/* Execution error */}
                            {execution.errorSummary && (
                                <section className="rounded-lg border border-destructive/40 bg-destructive/5 p-4">
                                    <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-destructive">
                                        <XCircle className="h-4 w-4" />
                                        Execution failed
                                    </div>

                                    <p className="text-sm text-foreground">
                                        {execution.errorSummary}
                                    </p>
                                </section>
                            )}

                            {/* Execution timeline */}
                            <section className="space-y-4">
                                <div className="flex items-center justify-between gap-2">
                                    <h3 className="text-sm font-semibold">
                                        Execution Timeline
                                    </h3>

                                    <span className="text-xs text-muted-foreground">
                                        {execution.steps.length} steps
                                    </span>
                                </div>

                                <div className="space-y-0">
                                    {execution.steps.map((step, index) => {
                                        const StepIcon = stepStatusIcons[step.status];

                                        return (
                                            <div
                                                key={step.id}
                                                className="relative flex gap-3 pb-6 last:pb-0"
                                            >
                                                {index < execution.steps.length - 1 && (
                                                    <div className="absolute bottom-0 left-[13px] top-7 w-px bg-border" />
                                                )}

                                                <div
                                                    className={`relative z-10 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-background ${stepStatusStyles[step.status]}`}
                                                >
                                                    <StepIcon
                                                        className={`h-5 w-5 ${step.status === 'running' ? 'animate-spin' : ''
                                                            }`}
                                                    />
                                                </div>

                                                <div className="min-w-0 flex-1 space-y-2 rounded-lg border bg-card p-3">
                                                    <div className="flex flex-wrap items-start justify-between gap-2">
                                                        <div>
                                                            <h4 className="text-sm font-semibold">
                                                                {step.name}
                                                            </h4>

                                                            <p className="mt-1 text-xs capitalize text-muted-foreground">
                                                                {step.kind} · {step.status}
                                                            </p>
                                                        </div>

                                                        <span className="text-xs font-mono text-muted-foreground">
                                                            {formatDuration(step.durationMs)}
                                                        </span>
                                                    </div>

                                                    <p className="text-sm leading-relaxed text-muted-foreground">
                                                        {step.description}
                                                    </p>

                                                    {step.inputSummary && (
                                                        <div className="rounded-md bg-muted/40 p-2 text-xs">
                                                            <span className="font-semibold">
                                                                Input:
                                                            </span>{' '}
                                                            {step.inputSummary}
                                                        </div>
                                                    )}

                                                    {step.outputSummary && (
                                                        <div className="rounded-md bg-muted/40 p-2 text-xs">
                                                            <span className="font-semibold">
                                                                Output:
                                                            </span>{' '}
                                                            {step.outputSummary}
                                                        </div>
                                                    )}

                                                    {step.errorMessage && (
                                                        <div className="rounded-md border border-destructive/30 bg-destructive/5 p-2 text-xs text-destructive">
                                                            <span className="font-semibold">
                                                                Error:
                                                            </span>{' '}
                                                            {step.errorMessage}
                                                        </div>
                                                    )}

                                                    <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
                                                        <span>
                                                            Started: {formatTimestamp(step.startedAt)}
                                                        </span>

                                                        <span>
                                                            Completed: {formatTimestamp(step.completedAt)}
                                                        </span>
                                                    </div>
                                                </div>
                                            </div>
                                        );
                                    })}
                                </div>
                            </section>

                            <div className="flex items-center justify-between border-t pt-4 text-xs text-muted-foreground">
                                <span>SupportFlow Synthetic Execution Record</span>

                                <span className="flex items-center gap-1">
                                    <Circle className="h-2 w-2 fill-current" />
                                    Demo data
                                </span>
                            </div>
                        </div>
                    </>
                )}
            </DialogContent>
        </Dialog>
    );
}
