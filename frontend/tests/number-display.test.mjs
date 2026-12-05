import test from 'node:test';
import assert from 'node:assert/strict';
import { formatNumber, exactNumber } from '../src/lib/numberDisplay.ts';

test('metric-specific display preserves useful differences and raw values', () => {
  const raw = { psnr: 31.234567, ssim: .984123456789, error: 1.234567e-8 };
  assert.equal(formatNumber(raw.psnr, 'image.psnr'), '31.23');
  assert.equal(formatNumber(.9841, 'image.ssim'), '0.9841');
  assert.equal(formatNumber(.9811, 'image.ssim'), '0.9811');
  assert.equal(formatNumber(1.004, 'image.rmse'), '1.004');
  assert.equal(formatNumber(.996, 'image.rmse'), '0.996');
  assert.equal(formatNumber(raw.error), '1.23457e-8');
  assert.equal(formatNumber('+infinity', 'image.psnr'), '∞');
  assert.equal(exactNumber(raw.ssim), '0.984123456789');
  assert.equal(raw.ssim, .984123456789);
  assert.equal(formatNumber('source prose 1.234567'), 'source prose 1.234567');
});

test('zeros, missing values and exceptional values have explicit displays', () => {
  assert.equal(formatNumber(0, 'pixels'), '0');
  assert.equal(formatNumber(0, 'image.ssim'), '0.0000');
  assert.equal(formatNumber(null), '—');
  assert.equal(formatNumber(NaN), '—');
  assert.equal(formatNumber('-infinity'), '−∞');
});
