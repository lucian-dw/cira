import test from 'node:test';
import assert from 'node:assert/strict';
import { unified } from 'unified';
import remarkParse from 'remark-parse';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import { remarkResults, resultMetrics } from '../src/lib/resultPresentation.ts';
import { remarkLegacyMath, remarkMathState, normalizeMath } from '../src/lib/mathSyntax.ts';

const parse = async (value, references = {}, streaming = false) => {
  const parser = unified().use(remarkParse).use(remarkGfm).use(remarkMath)
    .use(remarkLegacyMath).use(remarkMathState, { streaming }).use(remarkResults, { references });
  return parser.run(parser.parse(value), { value });
};

test('authored metric tables keep every column and exact text', async () => {
  const source = '| 区域 | RMSE | SSIM | 像素 |\n|---|---|---|---|\n|foreground|30.1540128687|.345761|1584|';
  const table = (await parse(source)).children[0];
  assert.equal(table.children[1].children.length, 4);
  assert.deepEqual(table.children[1].children.map(c => c.children[0].value), ['foreground', '30.1540128687', '.345761', '1584']);
});

test('primary-region numerical values take precedence over global fallbacks', () => {
  assert.deepEqual(resultMetrics({ protocol: { region: 'foreground' }, metrics: { 'image.rmse': 30 },
    regional_metrics: { foreground: { metrics: { 'image.rmse': 12.123456789, 'image.psnr': 18.61 } } } }),
    { 'image.rmse': 12.123456789, 'image.psnr': 18.61 });
});

test('existing links and code have stable identity; bare IDs use token boundaries', async () => {
  const refs = { 'run-a': { label: '运行 A', url: 'evidence:run/run-a' } };
  const tree = await parse('run-a2 run-a-old run-a\n\n`run-a`\n\n[run-a](evidence:run/run-b)', refs);
  assert.equal(tree.children[0].children.filter(n => n.type === 'link').length, 1);
  assert.equal(tree.children[1].children[0].type, 'inlineCode');
  assert.equal(tree.children[2].children[0].url, 'evidence:run/run-b');
  assert.equal(tree.children[2].children[0].children[0].value, 'run-a');
});

test('blank header remains authored content', async () => {
  const tree = await parse('| | A | B |\n|---|---|---|\n|x|1|2|');
  assert.equal(tree.children[0].children[0].children[0].children.length, 0);
});

test('legacy math uses grammar inside containers', async () => {
  const source = '1. 推导\n\n   \\[\\frac{a}{b}\\]\n\n   然后解释。';
  const tree = await parse(source);
  assert.equal(tree.children.length, 1);
  assert.equal(tree.children[0].type, 'list');
  const block = tree.children[0].children[0].children[1];
  assert.equal(block.children[0].type, 'inlineMath');
  assert.equal(block.children[0].value, '\\frac{a}{b}');
});

test('standard lists, code fences, headings and nested math keep their content', async () => {
  for (const source of ['标题\n---', '    ---\n    \\(a\\)', '````text\n```\n\\[x\\]\n---\n````']) {
    assert.equal(normalizeMath(source), source);
  }
  assert.equal((await parse('标题\n---')).children[0].type, 'heading');
  assert.equal((await parse('$$\n\\boxed{\\frac{a}{b}}\n$$')).children[0].value, '\\boxed{\\frac{a}{b}}');
});

test('open trailing math fence is pending only during streaming', async () => {
  const source = '$$\n\\frac{a}{';
  assert.equal((await parse(source, {}, true)).children[0].data.hProperties['data-math-state'], 'pending');
  assert.equal((await parse(source, {}, false)).children[0].data.hProperties['data-math-state'], 'complete');
  assert.equal((await parse('$$\nx=y\n$$', {}, true)).children[0].data.hProperties['data-math-state'], 'complete');
});


test('multiline legacy display preserves list and quote containers', async () => {
  const root = await parse("\\[\n\\begin{aligned}\na&=b\\\\\nc&=d\n\\end{aligned}\n\\]");
  assert.equal(root.children[0].type, 'math');
  assert.ok(root.children[0].value.includes('a&=b'));
  const list = await parse("1. 推导\n\n   \\[\n   a=b\n   \\]\n\n   继续解释");
  assert.equal(list.children.length, 1);
  assert.equal(list.children[0].children[0].children[1].type, 'math');
  assert.equal(list.children[0].children[0].children[1].value, 'a=b');
  const quote = await parse("> \\[\n> a=b\n> \\]");
  assert.equal(quote.children[0].children[0].type, 'math');
  assert.equal(quote.children[0].children[0].value, 'a=b');
});
