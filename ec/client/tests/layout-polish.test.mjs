import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const root = resolve(import.meta.dirname, '..');
const read = path => readFileSync(resolve(root, path), 'utf8');

const style = read('css/style.css');
const detailedGraph = read('detailed-knowledge-graph.html');
const portrait = read('electric-portrait-overview.html');
const prediction = read('electric-power-prediction.html');
const profile = read('profile.html');
const userManagement = read('user-management.html');

for (const [name, source] of Object.entries({ detailedGraph, portrait, profile })) {
  assert.doesNotMatch(source, /667eea|764ba2|6f42c1|9C27B0|9b59b6/i, `${name} should not keep purple theme colors`);
}

assert.match(style, /--ec-accent/, 'shared style should define non-purple accent tokens');
assert.match(style, /\.modal\s+\.btn-close/, 'shared style should normalize Bootstrap modal close buttons');
assert.match(style, /\.modal\s+\.btn-close::before[\s\S]*content:\s*"\\00d7"[\s\S]*color:\s*#111827/, 'modal close controls should render a visible black x');
assert.match(style, /body\.modal-open\s*>\s*button\.btn-close/, 'shared style should hide orphan close controls injected at page corner');
assert.match(style, /\.header\s+\.container[\s\S]*grid-template-columns:\s*minmax\(0, 1fr\) auto minmax\(0, 1fr\)/, 'standard headers should center the page title');
assert.match(style, /\.header-actions[\s\S]*grid-column:\s*3[\s\S]*justify-self:\s*end/, 'standard header actions should align to the right edge');

assert.match(profile, /class="settings-container workbench-narrow"/, 'profile page should use the wider workbench layout');
assert.match(profile, /<header class="header">[\s\S]*<h1>个人设置<\/h1>[\s\S]*class="header-actions"/, 'profile page should use the unified centered header');
assert.doesNotMatch(profile, /<span>⚡<\/span>\s*电碳知识管理与决策平台/, 'profile navbar should not repeat the platform title in the left corner');
assert.match(userManagement, /class="container admin-workbench"/, 'user management should use compact admin layout');
assert.match(userManagement, /<header class="header">[\s\S]*<h1>用户管理<\/h1>[\s\S]*class="header-actions"/, 'user management should use the unified centered header');
assert.doesNotMatch(userManagement, /<span>电碳知识管理与决策平台<\/span>/, 'user management navbar should not repeat the platform title in the left corner');
assert.match(prediction, /\.page\{width:calc\(100% - clamp\(24px, 2vw, 40px\)\);max-width:none/, 'prediction page should use a fluid content shell');
assert.match(prediction, /\.header \.container\{[^}]*grid-template-columns:minmax\(0,1fr\) auto minmax\(0,1fr\)/, 'prediction header should center the page title');
assert.match(portrait, /\.ydhxfx-container \{ width: 100%; margin: 0;/, 'portrait page should use a fluid content shell');
assert.match(detailedGraph, /background:#edf5f7/, 'detailed graph should use light neutral background instead of purple');

console.log('layout polish checks passed');
