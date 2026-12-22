import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const root = resolve(import.meta.dirname, '..');
const read = path => readFileSync(resolve(root, path), 'utf8');

const loginHtml = read('index.html');
const registerHtml = read('register.html');
const authJs = read('js/auth.js');

assert.match(loginHtml, /id="loginForm"/, 'login page keeps the login form');
assert.doesNotMatch(loginHtml, /id="registerForm"/, 'login page must not render the register form');
assert.match(loginHtml, /href="register\.html"/, 'login page links to the standalone register page');
assert.doesNotMatch(loginHtml, /auth-face|auth-switch|is-register/, 'login page no longer uses the flip-card auth structure');
assert.doesNotMatch(loginHtml, /云南省智能系统与计算重点实验室<\/p>/, 'login page should not show the old brand subtitle in the card');

assert.match(registerHtml, /id="registerForm"/, 'register page keeps the register form');
assert.doesNotMatch(registerHtml, /id="loginForm"/, 'register page must not render the login form');
assert.match(registerHtml, /href="index\.html"/, 'register page links back to the standalone login page');
assert.doesNotMatch(registerHtml, /auth-face|auth-switch|is-register/, 'register page no longer uses the flip-card auth structure');
assert.doesNotMatch(registerHtml, /加入电碳知识管理与决策平台/, 'register page should not show the extra subtitle line');

assert.doesNotMatch(authJs, /setAuthMode|setupModeSwitching|data-target-mode/, 'auth script should not depend on flip-card mode switching');

console.log('auth structure checks passed');
