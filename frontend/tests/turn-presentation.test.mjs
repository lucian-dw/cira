import test from 'node:test';
import assert from 'node:assert/strict';
import { turnText } from '../src/lib/turnPresentation.ts';

test('every paused boundary renders the durable runtime notice', () => {
  for (const finish_reason of ['waiting_approval', 'needs_input', 'waiting_for_configuration',
    'waiting_for_command', 'waiting_for_ssh', 'waiting_for_experiment', 'context_limit', 'model_error']) {
    const turn = {finish_reason, partial_text:'Saved authoritative notice'};
    assert.equal(turnText(turn), turn.partial_text);
    assert.ok(turnText({...turn, partial_text:''}).trim());
  }
});
test('legacy empty completion is visible without inventing task success', () => {
  for (const answer of ['', ' \n', undefined])
    assert.match(turnText({finish_reason:'completed', partial_text:''}, answer), /未生成结果说明/);
  assert.equal(turnText({finish_reason:'completed', partial_text:'fallback'}, 'Real result'), 'Real result');
});
test('streaming keeps the current partial response', () => {
  assert.equal(turnText({finish_reason:null, partial_text:'Current stream'}, 'Earlier text'), 'Current stream');
});
