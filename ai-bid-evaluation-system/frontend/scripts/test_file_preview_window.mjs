/**
 * Unit tests for attachment preview window opener helpers.
 * Run: node scripts/test_file_preview_window.mjs
 */

import assert from 'node:assert/strict'

import { buildFilePreviewPath, openFilePreviewWindow } from '../src/utils/filePreviewWindow.js'

function testBuildPath() {
  assert.equal(buildFilePreviewPath({ id: 12, project_id: 3 }), '/file-preview/12?projectId=3')
  assert.equal(buildFilePreviewPath({ id: 'a b', project_id: '9' }), '/file-preview/a%20b?projectId=9')
  assert.equal(buildFilePreviewPath({ id: 1 }), null)
  assert.equal(buildFilePreviewPath(null), null)
}

function testOpenTabSuccess() {
  const calls = []
  const fakeWindow = { opener: { marker: 'parent' }, focus() {} }
  const result = openFilePreviewWindow({ id: 8, project_id: 2 }, (url, name, features) => {
    calls.push({ url, name, features })
    return fakeWindow
  })
  assert.equal(result.opened, true)
  assert.equal(result.blocked, false)
  assert.equal(result.path, '/file-preview/8?projectId=2')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, '/file-preview/8?projectId=2')
  assert.equal(calls[0].name, '_blank')
  assert.equal(calls[0].features, undefined)
  assert.equal(fakeWindow.opener, null)
}

function testOpenTabBlocked() {
  const result = openFilePreviewWindow({ id: 8, project_id: 2 }, () => null)
  assert.equal(result.opened, false)
  assert.equal(result.blocked, true)
  assert.equal(result.path, '/file-preview/8?projectId=2')
}

testBuildPath()
testOpenTabSuccess()
testOpenTabBlocked()
console.log('test_file_preview_window: ok')
