
import { DEMO_WORKFLOW_EXECUTIONS } from './workflow-fixtures';

import type {
    WorkflowExecutionRecord,
    WorkflowExecutionMetrics,
    WorkflowRunStatus,
} from './workflow-types';

export interface WorkflowExecutionFilters {
    searchQuery?: string;
    status?: WorkflowRunStatus | 'all';
    dateFrom?: string;
    dateTo?: string;
}

/**
 * Returns all demo workflow executions, newest first.
 */
export function getAllWorkflowExecutions(): WorkflowExecutionRecord[] {
    return [...DEMO_WORKFLOW_EXECUTIONS].sort(
        (a, b) =>
            new Date(b.startedAt).getTime() -
            new Date(a.startedAt).getTime()
    );
}

/**
 * Finds an execution using its run ID.
 */
export function getWorkflowExecutionById(
    id: string
): WorkflowExecutionRecord | undefined {
    return DEMO_WORKFLOW_EXECUTIONS.find(
        (record) => record.id === id
    );
}

/**
 * Searches workflow executions by ID, name, trigger,
 * initiator, related ticket, order, and error summary.
 */
export function searchWorkflowExecutions(
    query: string
): WorkflowExecutionRecord[] {
    const normalizedQuery = query.trim().toLowerCase();

    if (!normalizedQuery) {
        return getAllWorkflowExecutions();
    }

    return getAllWorkflowExecutions().filter((record) => {
        const searchableFields = [
            record.id,
            record.workflow,
            record.trigger,
            record.initiatedBy,
            record.relatedTicketId ?? '',
            record.relatedOrderId ?? '',
            record.errorSummary ?? '',
        ];

        return searchableFields.some((field) =>
            field.toLowerCase().includes(normalizedQuery)
        );
    });
}

/**
 * Filters workflow executions by search, status, and date range.
 * Date values use YYYY-MM-DD format and include both endpoints.
 */
export function filterWorkflowExecutions(
    filters: WorkflowExecutionFilters = {}
): WorkflowExecutionRecord[] {
    const {
        searchQuery = '',
        status = 'all',
        dateFrom,
        dateTo,
    } = filters;

    const normalizedQuery = searchQuery.trim().toLowerCase();

    return getAllWorkflowExecutions().filter((record) => {
        const searchableFields = [
            record.id,
            record.workflow,
            record.trigger,
            record.initiatedBy,
            record.relatedTicketId ?? '',
            record.relatedOrderId ?? '',
            record.errorSummary ?? '',
        ];

        const matchesSearch =
            !normalizedQuery ||
            searchableFields.some((field) =>
                field.toLowerCase().includes(normalizedQuery)
            );

        const matchesStatus =
            status === 'all' || record.status === status;

        const executionDate = record.startedAt.slice(0, 10);

        const matchesStartDate =
            !dateFrom || executionDate >= dateFrom;

        const matchesEndDate =
            !dateTo || executionDate <= dateTo;

        return (
            matchesSearch &&
            matchesStatus &&
            matchesStartDate &&
            matchesEndDate
        );
    });
}

/**
 * Calculates execution metrics from the supplied records.
 * Running executions are excluded from average duration
 * and success-rate calculations.
 */
export function getWorkflowExecutionMetrics(
    records: WorkflowExecutionRecord[] = DEMO_WORKFLOW_EXECUTIONS
): WorkflowExecutionMetrics {
    const successfulRuns = records.filter(
        (record) => record.status === 'success'
    ).length;

    const failedRuns = records.filter(
        (record) => record.status === 'failed'
    ).length;

    const runningRuns = records.filter(
        (record) => record.status === 'running'
    ).length;

    const completedRuns = successfulRuns + failedRuns;

    const completedDurations = records
        .filter(
            (record) =>
                record.status !== 'running' &&
                record.durationMs !== null
        )
        .map((record) => record.durationMs as number);

    const totalDuration = completedDurations.reduce(
        (sum, duration) => sum + duration,
        0
    );

    const averageDurationMs =
        completedDurations.length > 0
            ? Math.round(totalDuration / completedDurations.length)
            : 0;

    const successRate =
        completedRuns > 0
            ? Math.round((successfulRuns / completedRuns) * 1000) / 10
            : 0;

    return {
        totalRuns: records.length,
        successfulRuns,
        failedRuns,
        runningRuns,
        successRate,
        averageDurationMs,
    };
}
