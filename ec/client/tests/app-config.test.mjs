import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const appConfigSource = fs.readFileSync(new URL('../js/app-config.js', import.meta.url), 'utf8');

function buildConfig({ runtimeConfig = {}, localStorageValues = {}, url = 'http://example.com/' } = {}) {
  const location = new URL(url);
  const context = {
    window: {
      EC_RUNTIME_CONFIG: runtimeConfig,
      location: {
        protocol: location.protocol,
        hostname: location.hostname,
        origin: location.origin,
        port: location.port
      }
    },
    localStorage: {
      getItem(key) {
        return localStorageValues[key] ?? null;
      }
    }
  };

  vm.runInNewContext(appConfigSource, context);
  return context.window.APP_CONFIG;
}

{
  const config = buildConfig({
    localStorageValues: { 'ec.coreApiPort': '18082' },
    url: 'http://10.50.2.90/'
  });
  assert.equal(config.coreApiBaseUrl, 'http://10.50.2.90/api');
}

{
  const config = buildConfig({
    runtimeConfig: { coreApiPort: 18082, forceApiPort: true },
    url: 'http://localhost:5501/'
  });
  assert.equal(config.coreApiBaseUrl, 'http://localhost:5501/api');
}

console.log('app-config tests passed');
