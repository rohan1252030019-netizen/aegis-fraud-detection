const { app, BrowserWindow, dialog } = require("electron");
const { spawn } = require("child_process");
const http = require("http");
const path = require("path");

const WEB_PORT = Number(process.env.AEGIS_WEB_PORT || 3000);
const WEB_URL = process.env.AEGIS_WEB_URL || `http://127.0.0.1:${WEB_PORT}`;
let webServer;
let mainWindow;

function waitForServer(url, attempts = 60) {
  return new Promise((resolve, reject) => {
    const check = () => {
      const request = http.get(url, (response) => {
        response.resume();
        resolve();
      });

      request.on("error", () => {
        if (attempts-- <= 0) {
          reject(new Error(`AEGIS web server was not available at ${url}`));
          return;
        }
        setTimeout(check, 500);
      });
    };

    check();
  });
}

function startPackagedWebServer() {
  if (!app.isPackaged) return;

  const standaloneRoot = path.join(__dirname, "..", ".next", "standalone");
  const serverPath = path.join(standaloneRoot, "server.js");
  webServer = spawn(process.execPath, [serverPath], {
    cwd: standaloneRoot,
    env: {
      ...process.env,
      ELECTRON_RUN_AS_NODE: "1",
      HOSTNAME: "127.0.0.1",
      PORT: String(WEB_PORT),
    },
    windowsHide: true,
  });

  webServer.on("error", (error) => {
    dialog.showErrorBox("AEGIS could not start", error.message);
  });
}

async function createWindow() {
  startPackagedWebServer();

  try {
    await waitForServer(WEB_URL);
  } catch (error) {
    dialog.showErrorBox("AEGIS web console unavailable", error.message);
    app.quit();
    return;
  }

  mainWindow = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 1100,
    minHeight: 700,
    icon: path.join(__dirname, "icon.png"),
    show: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.once("ready-to-show", () => mainWindow.show());
  mainWindow.on("closed", () => {
    mainWindow = null;
  });
  await mainWindow.loadURL(WEB_URL);
}

app.whenReady().then(createWindow);

app.on("window-all-closed", () => {
  if (webServer) webServer.kill();
  if (process.platform !== "darwin") app.quit();
});

app.on("before-quit", () => {
  if (webServer) webServer.kill();
});