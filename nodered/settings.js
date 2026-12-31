/**
 * Node-RED settings for the colour sorter.
 *
 * This directory is its own userDir. That is not tidiness -- the default
 * userDir (~/.node-red) already holds the Festo MPS 203 flow, and starting
 * Node-RED without -u here would load the Festo flow instead, or overwrite
 * it on the first deploy. Always start with:
 *
 *     node-red -u <this directory> -p 1880
 *
 * start-nodered.ps1 does exactly that and nothing else.
 *
 * flows.json in this directory is a BUILD ARTEFACT of generate_flows.py.
 * Editing the flow in the browser and pressing Deploy writes over it, and
 * the next generator run writes over that. Change the generator.
 */
module.exports = {
    flowFile: 'flows.json',
    flowFilePretty: true,

    uiPort: process.env.PORT || 1880,

    // Loopback only. The same stance the Grafana install took: nothing here
    // is authenticated, so nothing here is reachable off this machine.
    uiHost: '127.0.0.1',

    // The sqlite config node stores a relative path, resolved against the
    // working directory. Pinning it here means the store lands in
    // nodered/data/ whichever directory Node-RED was launched from -- the
    // same class of mistake as FUXA's workDir/rootDir split, which wrote
    // _db and _logs into the package and served _widgets from a folder
    // holding only a README.
    userDir: __dirname,

    logging: {
        console: {
            level: 'info',
            metrics: false,
            audit: false
        }
    },

    exportGlobalContextKeys: false,

    editorTheme: {
        projects: { enabled: false },
        page: { title: 'Colour Sorter - Node-RED' },
        header: { title: 'Colour Sorter' }
    },

    functionGlobalContext: {},

    // The dashboard lives at /ui.
    ui: { path: 'ui' },

    debugMaxLength: 1000,
    mqttReconnectTime: 15000,
    serialReconnectTime: 15000
};
