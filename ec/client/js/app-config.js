(() => {
  const protocol = window.location.protocol === 'https:' ? 'https' : 'http';
  const host = window.location.hostname || 'localhost';
  const basePath = (window.location.pathname || '/').replace(/[^/]*$/, '');
  const coreApiBaseUrl = `${window.location.origin}${basePath}api`;

  window.APP_CONFIG = {
    protocol,
    host,
    basePath,
    coreApiPort: null,
    coreApiBaseUrl,
    clientPort: null,
    portraitOriginCandidates: [coreApiBaseUrl.replace(/\/api$/, '').replace(/\/+$/, '')],
    portraitApiCandidates: [coreApiBaseUrl]
  };
})();
