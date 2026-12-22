(() => {
  const protocol = window.location.protocol === 'https:' ? 'https' : 'http';
  const host = window.location.hostname || 'localhost';
  const coreApiBaseUrl = `${window.location.origin}/api`;

  window.APP_CONFIG = {
    protocol,
    host,
    coreApiPort: null,
    coreApiBaseUrl,
    clientPort: null,
    portraitOriginCandidates: [coreApiBaseUrl.replace(/\/api$/, '')],
    portraitApiCandidates: [coreApiBaseUrl]
  };
})();
