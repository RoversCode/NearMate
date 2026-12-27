const { contextBridge, ipcRenderer } = require("electron");
contextBridge.exposeInMainWorld("probe", {
  send: result => ipcRenderer.send("result", result),
  receive: callback => ipcRenderer.on("cmd", (_event, value) => callback(value))
});
