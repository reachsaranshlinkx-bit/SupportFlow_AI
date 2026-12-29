export const TICKET_UUID_REGEX =
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type TicketRouteResolution =
    | { kind: 'demo'; ticketId: string }
    | { kind: 'live'; ticketId: string }
    | { kind: 'not-found' };

export function isValidTicketUuid(ticketId: string): boolean {
    return TICKET_UUID_REGEX.test(ticketId);
}

export function resolveTicketRoute(
    ticketId: string,
    isDemoTicket: boolean
): TicketRouteResolution {
    if (isDemoTicket) {
        return { kind: 'demo', ticketId };
    }

    if (isValidTicketUuid(ticketId)) {
        return { kind: 'live', ticketId };
    }

    return { kind: 'not-found' };
}

export function getValidTicketQueryId(
    value: string | string[] | undefined
): string | undefined {
    return typeof value === 'string' && isValidTicketUuid(value)
        ? value
        : undefined;
}