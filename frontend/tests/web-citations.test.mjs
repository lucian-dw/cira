import test from "node:test";
import assert from "node:assert/strict";
import {
  buildWebSourceCatalog,
  extractInlineWebCitations,
  remarkWebCitations,
  webDocumentKey,
  webSourceKey,
} from "../src/lib/webCitations.ts";

test("webDocumentKey unifies document variants while webSourceKey preserves versions and #fragments", () => {
  assert.equal(
    webDocumentKey("https://arxiv.org/abs/2209.14687"),
    webDocumentKey("https://arxiv.org/html/2209.14687v4#footnote5"),
  );
  // Same arXiv version across abs/html unifies, while distinct versions & anchors remain distinct.
  assert.equal(
    webSourceKey("https://arxiv.org/abs/2209.14687v4"),
    webSourceKey("https://arxiv.org/html/2209.14687v4"),
  );
  assert.notEqual(
    webSourceKey("https://arxiv.org/html/2209.14687v4#alg1"),
    webSourceKey("https://arxiv.org/html/2209.14687v4#footnote5"),
  );
  assert.notEqual(
    webSourceKey("https://arxiv.org/abs/2209.14687v1"),
    webSourceKey("https://arxiv.org/abs/2209.14687v4"),
  );
  // GitHub blob/raw unify when fragment matches, and stay distinct across line ranges.
  assert.equal(
    webSourceKey(
      "https://github.com/DPS2022/diffusion-posterior-sampling/blob/main/guided_diffusion/condition_methods.py#L28-L44",
    ),
    webSourceKey(
      "https://raw.githubusercontent.com/DPS2022/diffusion-posterior-sampling/main/guided_diffusion/condition_methods.py#L28-L44",
    ),
  );
  assert.notEqual(
    webSourceKey(
      "https://github.com/DPS2022/diffusion-posterior-sampling/blob/main/guided_diffusion/condition_methods.py#L28-L44",
    ),
    webSourceKey(
      "https://github.com/DPS2022/diffusion-posterior-sampling/blob/main/guided_diffusion/condition_methods.py#L80-L95",
    ),
  );
});

test("extractInlineWebCitations keeps distinct anchors/versions separate while hydrating shared paper title & snapshot offsets", () => {
  const catalog = buildWebSourceCatalog([
    {
      tool: "web_search",
      result: {
        value: {
          results: [
            {
              title: "Diffusion Posterior Sampling for General Noisy Inverse Problems",
              url: "https://arxiv.org/abs/2209.14687v4",
              arxiv_id: "2209.14687v4",
              date: "2024-05-20",
              source: "arxiv",
            },
          ],
        },
      },
    },
    {
      tool: "web_fetch",
      arguments: { url: "https://arxiv.org/html/2209.14687v4#alg1" },
      result: {
        value: {
          artifact_id: "art-dps",
          title: "Diffusion Posterior Sampling for General Noisy Inverse Problems",
          url: "https://arxiv.org/html/2209.14687v4#alg1",
          canonical_url: "https://arxiv.org/html/2209.14687v4#alg1",
          source_kind: "arxiv_html",
          locator: "#alg1",
          offset: 4200,
          next_offset: 6800,
        },
      },
    },
    {
      tool: "web_fetch",
      arguments: { url: "https://arxiv.org/html/2209.14687v4#footnote5" },
      result: {
        value: {
          artifact_id: "art-dps",
          title: "Diffusion Posterior Sampling for General Noisy Inverse Problems",
          url: "https://arxiv.org/html/2209.14687v4#footnote5",
          canonical_url: "https://arxiv.org/html/2209.14687v4#footnote5",
          source_kind: "arxiv_html",
          locator: "#footnote5",
          offset: 11850,
          next_offset: 13200,
        },
      },
    },
    {
      tool: "web_fetch",
      arguments: {
        url: "https://github.com/DPS2022/diffusion-posterior-sampling/blob/main/guided_diffusion/condition_methods.py",
      },
      result: {
        value: {
          artifact_id: "art-code",
          title: "guided_diffusion/condition_methods.py",
          url: "https://github.com/DPS2022/diffusion-posterior-sampling/blob/main/guided_diffusion/condition_methods.py",
          canonical_url:
            "https://raw.githubusercontent.com/DPS2022/diffusion-posterior-sampling/main/guided_diffusion/condition_methods.py",
          source_kind: "code",
          locator: "L28-L44",
          offset: 600,
          next_offset: 1400,
        },
      },
    },
  ]);

  const md = [
    "Algorithm 1 见 [1](https://arxiv.org/html/2209.14687v4#alg1)，脚注 5 说明代码去掉因子 2 [2](https://arxiv.org/html/2209.14687v4#footnote5)，官方实现见 [3](https://github.com/DPS2022/diffusion-posterior-sampling/blob/main/guided_diffusion/condition_methods.py)。",
    "再次引用脚注 5 [2](https://arxiv.org/html/2209.14687v4#footnote5) 应复用编号 2；引用旧版 [4](https://arxiv.org/abs/2209.14687v1) 保持独立。",
    "```python\n# [9](https://example.com/ignored-in-code)\n```",
    "普通外部链接 [PyTorch 文档](https://pytorch.org/docs/stable/) 保持原样。",
  ].join("\n\n");

  const bundle = extractInlineWebCitations(md, catalog);
  assert.equal(bundle.items.length, 4);
  assert.equal(bundle.items[0].url, "https://arxiv.org/html/2209.14687v4#alg1");
  assert.equal(bundle.items[0].artifactId, "art-dps");
  assert.equal(bundle.items[0].offset, 4200);
  assert.equal(bundle.items[1].url, "https://arxiv.org/html/2209.14687v4#footnote5");
  assert.equal(bundle.items[1].artifactId, "art-dps");
  assert.equal(bundle.items[1].offset, 11850);
  assert.match(bundle.items[1].meta, /#footnote5/);
  assert.equal(bundle.items[2].kind, "code");
  assert.equal(bundle.items[2].locator, "L28-L44");
  assert.equal(bundle.items[3].url, "https://arxiv.org/abs/2209.14687v1");
  assert.equal(
    bundle.items[3].title,
    "Diffusion Posterior Sampling for General Noisy Inverse Problems",
  );
  assert.equal(bundle.items[3].artifactId, undefined);

  // Raw GitHub URLs in model citations are normalized to readable GitHub blob links, and match: prefix is stripped.
  const rawBundle = extractInlineWebCitations(
    "实现见 [1](https://raw.githubusercontent.com/DPS2022/diffusion-posterior-sampling/main/guided_diffusion/condition_methods.py)。",
    buildWebSourceCatalog([
      {
        tool: "web_fetch",
        result: {
          value: {
            title: "condition_methods.py",
            canonical_url:
              "https://raw.githubusercontent.com/DPS2022/diffusion-posterior-sampling/main/guided_diffusion/condition_methods.py",
            source_kind: "code",
            locator: "match:grad_and_value",
          },
        },
      },
    ]),
  );
  assert.equal(
    rawBundle.items[0].url,
    "https://github.com/DPS2022/diffusion-posterior-sampling/blob/main/guided_diffusion/condition_methods.py",
  );
  assert.equal(rawBundle.items[0].locator, "grad_and_value");
  assert.ok(!rawBundle.items[0].meta.includes("match:"));
});

test("remarkWebCitations annotates only numeric external links and preserves normal prose links", () => {
  const bundle = extractInlineWebCitations(
    "结论见 [1](https://arxiv.org/html/2209.14687v4#footnote5) 与 [2](https://github.com/DPS2022/diffusion-posterior-sampling)。",
  );
  const tree = {
    type: "root",
    children: [
      {
        type: "paragraph",
        children: [
          {
            type: "link",
            url: "https://arxiv.org/html/2209.14687v4#footnote5",
            children: [{ type: "text", value: "1" }],
          },
          {
            type: "link",
            url: "https://arxiv.org/abs/2209.14687",
            children: [{ type: "text", value: "arXiv 原文" }],
          },
          {
            type: "link",
            url: "evidence:run/r1",
            children: [{ type: "text", value: "1" }],
          },
        ],
      },
    ],
  };

  remarkWebCitations({ citations: bundle })(tree);
  const [citeLink, normalLink, evidenceLink] = tree.children[0].children;
  assert.equal(citeLink.data?.hProperties?.["data-web-citation"], "1");
  assert.equal(normalLink.data, undefined);
  assert.equal(evidenceLink.data, undefined);
});

test("buildWebSourceCatalog hydrates read_context_artifact web snapshots across follow-up turns", () => {
  const catalog = buildWebSourceCatalog([
    {
      tool: "read_context_artifact",
      arguments: { artifact_id: "artifact-web-99", offset: 1200 },
      result: {
        ok: true,
        value: {
          artifact_id: "artifact-web-99",
          title: "Diffusion Posterior Sampling for General Noisy Inverse Problems",
          url: "https://arxiv.org/html/2209.14687v4",
          canonical_url: "https://arxiv.org/html/2209.14687v4",
          source_kind: "arxiv_html",
          offset: 1200,
          next_offset: 5200,
          untrusted_external_web: true,
        },
      },
    },
  ]);

  const bundle = extractInlineWebCitations(
    "压缩回读后继续引用该论文 [1](https://arxiv.org/html/2209.14687v4)。",
    catalog,
  );
  assert.equal(bundle.items.length, 1);
  assert.equal(
    bundle.items[0].title,
    "Diffusion Posterior Sampling for General Noisy Inverse Problems",
  );
  assert.equal(bundle.items[0].artifactId, "artifact-web-99");
  assert.equal(bundle.items[0].offset, 1200);
});
