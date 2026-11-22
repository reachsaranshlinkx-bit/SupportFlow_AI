
export type WorkflowRunStatus =
    | 'success'
    | 'failed'
    | 'running';

export type WorkflowStepStatus =
    | 'success'
    | 'failed'
    | 'running'
    | 'skipped';

export type WorkflowStepKind =
    | 'trigger'
    | 'condition'
    | 'action'
    | 'approval'
    | 'notification';

export interface WorkflowExecutionStep {
    id: string;
    name: string;
    kind: WorkflowStepKind;
    status: WorkflowStepStatus;
    description: string;

    startedAt: string;
    completedAt: string | null;
    durationMs: number | null;

    inputSummary?: string;
    outputSummary?: string;
    errorMessage?: string;
}

export interface WorkflowExecutionRecord {
    id: string;
    workflow: string;
    trigger: string;
    status: WorkflowRunStatus;

    startedAt: string;
    completedAt: string | null;
    durationMs: number | null;

    steps: WorkflowExecutionStep[];

    initiatedBy: string;
    relatedTicketId?: string;
    relatedOrderId?: string;
    errorSummary?: string;

    isDemo: true;
}

export interface WorkflowExecutionMetrics {
    totalRuns: number;
    successfulRuns: number;
    failedRuns: number;
    runningRuns: number;
    successRate: number;
    averageDurationMs: number;
}
