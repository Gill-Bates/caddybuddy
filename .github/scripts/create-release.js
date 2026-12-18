// .github/scripts/create-release.js
// Replaces the GitHub Release of a published image; env: VERSION, IMAGE_NAME, ARCHES, LATEST_MOVED.
'use strict';

const fs = require('node:fs');
const path = require('node:path');

function requireEnv(name) {
  const value = (process.env[name] || '').trim();
  if (!value) throw new Error(`Missing required environment variable ${name}`);
  return value;
}

// "v1.4" -> "1.4.0", "1.2-rc.1" -> "1.2.0-rc.1". The prerelease suffix is kept:
// 1.2.0-rc.1 and 1.2.0 are different releases.
function normalizeVersion(value) {
  const [main, ...suffix] = value.replace(/^v/, '').split('-');
  const parts = main.split('.');
  while (parts.length < 3) parts.push('0');
  return [parts.join('.'), ...suffix].join('-');
}

// Returns a description of the difference between two asset name lists, or ''.
function assetMismatch(actualNames, expectedNames) {
  const actual = [...actualNames].sort();
  const expected = [...expectedNames].sort();
  if (actual.length === expected.length && actual.every((n, i) => n === expected[i])) return '';
  const missing = expected.filter((n) => !actual.includes(n));
  const unexpected = actual.filter((n) => !expected.includes(n));
  return `expected ${expected.length} assets, found ${actual.length}` +
    ` (missing: ${missing.join(', ') || 'none'}; unexpected: ${unexpected.join(', ') || 'none'})`;
}

function extractVersionSection(markdown, targetVersion) {
  const headings = [...markdown.matchAll(/^## \[([^\]]+)\] - .+$/gm)];
  const exact = (label) => label === targetVersion || label === 'v' + targetVersion;
  const normalized = (label) => normalizeVersion(label) === normalizeVersion(targetVersion);

  // An exact heading always wins over a merely equivalent one ("1.4" vs "1.4.0").
  let index = headings.findIndex((m) => exact(m[1]));
  if (index === -1) index = headings.findIndex((m) => normalized(m[1]));
  if (index === -1) return null;

  const start = headings[index].index + headings[index][0].length;
  const end = index + 1 < headings.length ? headings[index + 1].index : markdown.length;
  // The older versions sit in a <details> block: cut at its opening (newest
  // section) or closing (last section) tag.
  return markdown.slice(start, end).split(/<\/?details\b/)[0].trim();
}

function readChangelogSection(version) {
  try {
    const section = extractVersionSection(fs.readFileSync('CHANGELOG.md', 'utf8'), version);
    if (!section) console.log(`No matching changelog section found for version ${version}`);
    return section;
  } catch (err) {
    console.log(`Could not read CHANGELOG.md: ${err.message}`);
    return null;
  }
}

module.exports = async ({ github, context }) => {
  const version = requireEnv('VERSION');
  const imageName = requireEnv('IMAGE_NAME');
  const arches = requireEnv('ARCHES').split(/\s+/).sort();
  const { owner, repo } = context.repo;
  const isPrerelease = version.includes('-');
  const latestMoved = (process.env.LATEST_MOVED || '').trim() === 'true';
  const tagName = `v${version}`;
  const runUrl = `https://github.com/${owner}/${repo}/actions/runs/${context.runId}`;
  const assetBase = `https://github.com/${owner}/${repo}/releases/download/${tagName}`;

  // Fail before touching the release if a report or its verdict is missing.
  const reports = arches.map((arch) => {
    const dir = path.join('trivy-reports', `trivy-findings-${arch}`);
    const assetName = `trivy-${arch}.json`;
    return {
      arch,
      assetName,
      data: fs.readFileSync(path.join(dir, assetName)),
      verdict: fs.readFileSync(path.join(dir, `trivy-${arch}.status`), 'utf8').trim(),
    };
  });

  const platformNote = arches.length > 1
    ? `multi-arch: ${arches.map((a) => `linux/${a}`).join(', ')}`
    : `linux/${arches[0]}`;

  const body = [
    '### Available Tags',
    `- \`${imageName}:${version}\` (${platformNote})`,
    latestMoved
      ? `- \`${imageName}:latest\` (${platformNote})`
      : '- `latest` unchanged: this release is a prerelease or not the newest stable one.',
    '',
    '### Security Scan Results',
    '',
    '| Architecture | Status | Findings |',
    '|---|---|---|',
    ...reports.map((r) => `| ${r.arch} | ${r.verdict} | [${r.assetName}](${assetBase}/${r.assetName}) |`),
    `| run | workflow details | [Actions Run](${runUrl}) |`,
    '',
    '> Scanned with [Trivy](https://trivy.dev/): the attached report is complete. The verdict counts ' +
      'HIGH and CRITICAL findings that have a fix available and no unexpired `.trivyignore` entry.',
    '',
    '### Changelog',
    readChangelogSection(version) || '_No matching CHANGELOG entry found for this version._',
  ].join('\n');

  const releaseFields = {
    owner,
    repo,
    tag_name: tagName,
    name: `CaddyBuddy ${tagName}`,
    body,
    prerelease: isPrerelease,
  };

  // listReleases also returns drafts (getReleaseByTag does not), so a draft left
  // behind by an interrupted run is replaced as well.
  const releases = await github.paginate(github.rest.repos.listReleases, { owner, repo, per_page: 100 });
  for (const old of releases.filter((r) => r.tag_name === tagName)) {
    await github.rest.repos.deleteRelease({ owner, repo, release_id: old.id });
    console.log(`Deleted previous release ${tagName} (id ${old.id}, draft: ${old.draft})`);
  }

  // make_latest is a string in the API; a prerelease or an older version never takes it.
  const makeLatest = latestMoved && !isPrerelease ? 'true' : 'false';
  // target_commitish pins a not-yet-existing tag to the commit this run built;
  // without it GitHub would create the tag on the default branch.
  const { data: release } = await github.rest.repos.createRelease({
    ...releaseFields,
    target_commitish: context.sha,
    draft: true,
    make_latest: makeLatest,
  });
  console.log(`Created draft release ${tagName}`);

  // Run artifacts expire after retention-days; attaching the scan reports as release
  // assets keeps the links in the body valid for as long as the release exists.
  for (const report of reports) {
    await github.rest.repos.uploadReleaseAsset({
      owner,
      repo,
      release_id: release.id,
      name: report.assetName,
      data: report.data,
      headers: {
        'content-type': 'application/json',
        'content-length': report.data.length,
      },
    });
    console.log(`Attached ${report.assetName}`);
  }

  const assets = await github.paginate(
    github.rest.repos.listReleaseAssets, { owner, repo, release_id: release.id, per_page: 100 },
  );
  const problem = assetMismatch(assets.map((a) => a.name), reports.map((r) => r.assetName));
  if (problem) throw new Error(`Draft ${tagName} is not ready to publish: ${problem}`);

  await github.rest.repos.updateRelease({
    ...releaseFields,
    release_id: release.id,
    target_commitish: context.sha,
    draft: false,
    make_latest: makeLatest,
  });
  console.log(`Published release ${tagName}`);
};

// Exported for tests/test_release_changelog.py.
module.exports.extractVersionSection = extractVersionSection;
module.exports.assetMismatch = assetMismatch;
