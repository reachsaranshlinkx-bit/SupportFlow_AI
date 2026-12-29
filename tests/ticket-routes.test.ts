import { test, describe } from 'node:test';
import assert from 'node:assert/strict';

import { DEMO_TICKETS } from '../lib/demo/ecommerce-fixtures';

import {
    resolveTicketRoute,
    isValidTicketUuid,
    getValidTicketQueryId,
} from '../lib/tickets/route-resolution';

const VALID_UUID = '11111111-1111-4111-8111-111111111111';

describe('SupportFlow AI — Ticket Route Resolution', () => {
    test('resolves a known demo ticket to demo mode', () => {
        const demoTicket = DEMO_TICKETS[0];

        assert.ok(demoTicket);

        assert.deepEqual(
            resolveTicketRoute(demoTicket.id, true),
            {
                kind: 'demo',
                ticketId: demoTicket.id,
            }
        );
    });

    test('resolves a valid UUID to live mode', () => {
        assert.deepEqual(
            resolveTicketRoute(VALID_UUID, false),
            {
                kind: 'live',
                ticketId: VALID_UUID,
            }
        );
    });

    test('accepts uppercase UUID characters', () => {
        const uppercaseUuid = VALID_UUID.toUpperCase();

        assert.equal(isValidTicketUuid(uppercaseUuid), true);

        assert.deepEqual(
            resolveTicketRoute(uppercaseUuid, false),
            {
                kind: 'live',
                ticketId: uppercaseUuid,
            }
        );
    });

    test('rejects malformed ticket identifiers', () => {
        assert.deepEqual(
            resolveTicketRoute('invalid-ticket-id', false),
            { kind: 'not-found' }
        );
    });

    test('does not treat a demo identifier as a live UUID', () => {
        const demoTicket = DEMO_TICKETS[0];

        assert.ok(demoTicket);

        assert.deepEqual(
            resolveTicketRoute(demoTicket.id, false),
            { kind: 'not-found' }
        );
    });

    test('accepts a valid scalar legacy ticket query parameter', () => {
        assert.equal(
            getValidTicketQueryId(VALID_UUID),
            VALID_UUID
        );
    });

    test('rejects invalid legacy query parameters', () => {
        assert.equal(
            getValidTicketQueryId('invalid-id'),
            undefined
        );
    });

    test('rejects array-valued legacy query parameters', () => {
        assert.equal(
            getValidTicketQueryId([VALID_UUID]),
            undefined
        );
    });

    test('rejects missing legacy ticket query parameters', () => {
        assert.equal(
            getValidTicketQueryId(undefined),
            undefined
        );
    });
});