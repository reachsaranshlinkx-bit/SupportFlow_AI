import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  PROCESSING_POLL_INTERVAL_MS,
  PROCESSING_POLL_MAX_ATTEMPTS,
  hasReachedPollLimit,
  isTerminalProcessingStatus,
} from './knowledge-processing-status';
import {
  canExecutePublish,
  canPublishRole,
  getAllowedPublishingActions,
} from './knowledge-publishing-actions';
import {
  MAX_UPLOAD_FILE_BYTES,
  slugifyTitle,
  validateUploadInputs,
} from './knowledge-upload-dialog';

describe('knowledge-base upload & polling helpers', () => {
  it('slugifies titles deterministically', () => {
    assert.equal(slugifyTitle('  Refund Policy (v1)!  '), 'refund-policy-v1');
    assert.equal(slugifyTitle('---'), '');
  });

  it('validates successful upload inputs', () => {
    const validFile = new File(['hello'], 'policy.pdf', {
      type: 'application/pdf',
    });
    assert.equal(
      validateUploadInputs({
        file: validFile,
        title: 'Policy',
        slug: 'policy',
        category: 'general',
        versionLabel: 'v1.0',
      }),
      null
    );
  });

  it('rejects missing file', () => {
    assert.ok(
      validateUploadInputs({
        file: null,
        title: 'Policy',
        slug: 'policy',
        category: 'general',
        versionLabel: 'v1.0',
      })
    );
  });

  it('rejects unsupported file extension', () => {
    const badExt = new File(['exe'], 'malware.exe', {
      type: 'application/octet-stream',
    });
    assert.ok(
      validateUploadInputs({
        file: badExt,
        title: 'Policy',
        slug: 'policy',
        category: 'general',
        versionLabel: 'v1.0',
      })?.includes('Unsupported file type')
    );
  });

  it('rejects empty file', () => {
    const emptyFile = new File([], 'empty.txt', { type: 'text/plain' });
    assert.ok(
      validateUploadInputs({
        file: emptyFile,
        title: 'Policy',
        slug: 'policy',
        category: 'general',
        versionLabel: 'v1.0',
      })?.includes('empty')
    );
  });

  it('accepts file at exact 25 MiB limit', () => {
    assert.equal(MAX_UPLOAD_FILE_BYTES, 26_214_400);
    const exactLimit = new File([new Uint8Array(MAX_UPLOAD_FILE_BYTES)], 'exact.pdf', {
      type: 'application/pdf',
    });
    assert.equal(
      validateUploadInputs({
        file: exactLimit,
        title: 'Exact',
        slug: 'exact',
        category: 'general',
        versionLabel: 'v1.0',
      }),
      null
    );
  });

  it('rejects file one byte above 25 MiB limit', () => {
    const overLimit = new File(
      [new Uint8Array(MAX_UPLOAD_FILE_BYTES + 1)],
      'oversized.pdf',
      { type: 'application/pdf' }
    );
    assert.ok(
      validateUploadInputs({
        file: overLimit,
        title: 'Over',
        slug: 'over',
        category: 'general',
        versionLabel: 'v1.0',
      })?.includes('25 MiB')
    );
  });

  it('enforces polling attempt limit', () => {
    assert.equal(PROCESSING_POLL_INTERVAL_MS, 3000);
    assert.equal(PROCESSING_POLL_MAX_ATTEMPTS, 40);
    assert.equal(hasReachedPollLimit(39), false);
    assert.equal(hasReachedPollLimit(40), true);
    assert.equal(hasReachedPollLimit(41), true);
  });

  it('identifies terminal processing statuses', () => {
    assert.equal(isTerminalProcessingStatus('indexed'), true);
    assert.equal(isTerminalProcessingStatus('failed'), true);
  });

  it('identifies non-terminal processing statuses', () => {
    assert.equal(isTerminalProcessingStatus('pending'), false);
    assert.equal(isTerminalProcessingStatus('extracting'), false);
    assert.equal(isTerminalProcessingStatus('chunking'), false);
    assert.equal(isTerminalProcessingStatus('embedding'), false);
    assert.equal(isTerminalProcessingStatus(null), false);
  });

  it('enforces role-based publishing visibility', () => {
    assert.equal(canPublishRole('admin'), true);
    assert.equal(canPublishRole('owner'), true);
    assert.equal(canPublishRole('agent'), false);
    assert.equal(canPublishRole('viewer'), false);
    assert.equal(canPublishRole(null), false);
  });

  it('returns exact allowed transitions per document status', () => {
    assert.deepEqual(getAllowedPublishingActions({ status: 'draft' }), [
      'publish',
      'archive',
    ]);
    assert.deepEqual(getAllowedPublishingActions({ status: 'under_review' }), [
      'publish',
      'return_to_draft',
      'archive',
    ]);
    assert.deepEqual(getAllowedPublishingActions({ status: 'published' }), [
      'unpublish',
      'archive',
    ]);
    assert.deepEqual(getAllowedPublishingActions({ status: 'archived' }), []);
  });

  it('requires indexed current version and valid status to publish', () => {
    assert.equal(
      canExecutePublish({
        status: 'draft',
        revision: 1,
        current_version: {
          id: 'v1',
          document_id: 'd1',
          workspace_id: 'w1',
          version_number: 1,
          version_label: 'v1.0',
          source_type: 'upload',
          processing_status: 'indexed',
          mime_type: 'text/plain',
          size_bytes: 10,
          original_filename: 'a.txt',
          created_at: '2026-01-01T00:00:00Z',
        },
      }),
      true
    );
    assert.equal(
      canExecutePublish({
        status: 'draft',
        revision: 1,
        current_version: {
          id: 'v1',
          document_id: 'd1',
          workspace_id: 'w1',
          version_number: 1,
          version_label: 'v1.0',
          source_type: 'upload',
          processing_status: 'pending',
          mime_type: 'text/plain',
          size_bytes: 10,
          original_filename: 'a.txt',
          created_at: '2026-01-01T00:00:00Z',
        },
      }),
      false
    );
    assert.equal(
      canExecutePublish({
        status: 'published',
        revision: 2,
        current_version: null,
      }),
      false
    );
  });
});
