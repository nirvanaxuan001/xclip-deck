import i18n from "i18next";
import { initReactI18next } from "react-i18next";

export const LANGUAGE_NAMES: Record<string, string> = {
  "en-US": "English",
  "zh-CN": "简体中文",
};

const resources = {
  "zh-CN": {
    translation: {
      common: {
        init: "初始化中...",
        settings: "设置",
        saving: "保存中...",
        savePort: "保存端口",
        copyFailedTitle: "复制失败",
        copyFailedBody: "无法复制文本到剪贴板，请手动复制",
      },
      service: {
        label: "文件传输服务",
        status: {
          switching: "正在切换...",
          running: "服务运行中",
          stopped: "服务已停止",
        },
      },
      access: {
        title: "访问方式",
        qrAria: "QR码: {{url}}",
        urlAria: "服务器URL地址",
      },
      transfer: {
        title: "传输记录",
        none: "当前无传输任务",
        sent: "已传输: {{size}}",
        speed: "速度: {{speed}}/s",
        remaining: "剩余: {{time}}",
        copy: {
          ready: "复制到剪贴板",
          copying: "复制中...",
          success: "复制成功",
        },
      },
      toasts: {
        serviceStartedTitle: "服务已启动",
        serviceStartedBody: "文件传输服务已成功启动",
        startFailedTitle: "启动失败",
        startFailedBody: "无法启动服务",
        serviceStoppedTitle: "服务已停止",
        serviceStoppedBody: "文件传输服务已停止",
        stopFailedTitle: "停止失败",
        stopFailedBody: "无法停止服务",
        toggleFailedTitle: "操作失败",
        toggleFailedBody: "切换服务状态时发生错误",
        settingsFailedTitle: "设置失败",
        autoCopyFailedBody: "无法更新自动复制设置",
        promptPathFailedBody: "无法更新上传路径设置",
        preventSleepFailedBody: "无法更新防休眠设置",
        languageFailedBody: "无法更新语言设置",
        downloadDirUpdatedTitle: "下载目录已更新",
        downloadDirFailedBody: "无法更新下载目录",
        filePickerFailedBody: "无法打开文件选择器",
        portInvalidTitle: "端口无效",
        portInvalidBody: "请输入 1-65535 之间的整数端口",
        portUpdatedTitle: "端口已更新",
        portUpdatedBody: "当前端口: {{port}}",
        portUpdateFailedBody: "无法更新端口",
      },
      ui: {
        title: "界面设置",
        showQr: {
          label: "显示二维码",
          description: "在主页展示二维码",
        },
        showUrl: {
          label: "显示访问地址",
          description: "在主页展示访问链接",
        },
        showTransfer: {
          label: "显示传输记录",
          description: "在主页展示传输状态",
        },
        language: {
          label: "界面语言",
          description: "选择界面显示语言",
          auto: "自动 (系统)",
        },
      },
      transferSettings: {
        title: "传输设置",
        text: {
          title: "文本传输",
          autoCopyLabel: "自动复制文本",
          autoCopyDesc: "收到文本后自动复制到剪贴板",
        },
        file: {
          title: "文件传输",
          promptPathLabel: "上传前选择路径",
          promptPathDesc: "每次上传前手动选择保存目录",
          preventSleepLabel: "下载时设备不休眠",
          preventSleepDesc: "传输文件期间阻止系统进入休眠",
          currentDir: "当前下载目录：{{path}}",
          chooseDir: "选择下载目录",
          unset: "未设置",
        },
      },
      wetype: {
        title: "微信输入法",
        enableLabel: "启用剪贴板同步",
        pairLabel: "配对码",
        pairHint: "手机微信输入法 → 跨设备粘贴 → 显示配对码，在下方输入即可绑定",
        pairButton: "绑定",
        pairing: "等待手机确认...",
        pairInvalid: "请输入 6 位配对码",
        pairTimeout: "配对超时，请重新生成配对码",
        pairSuccessTitle: "绑定成功",
        pairSuccessBody: "已绑定 {{name}}",
        pairUnknownDevice: "新设备",
        status: {
          unavailable: "同步组件未安装",
          disabled: "未启用",
          starting: "启动中...",
          runningPaired: "运行中 · 已绑定 {{count}} 台设备",
          runningUnpaired: "运行中 · 未绑定设备",
          error: "同步服务异常",
        },
        syncNow: "立即同步",
        syncing: "同步中...",
        syncTitle: "剪贴板同步",
        syncDone: "已从服务端拉取最新内容",
        syncNoChange: "服务端暂无新内容",
        syncFailed: "同步失败",
        copiedTitle: "微信输入法剪贴板",
        copiedBody: "已复制到 Steam 剪贴板（{{count}} 字符）",
        lastSync: "上次同步：{{time}}",
        neverSynced: "尚未同步",
        unbind: "解绑",
        unbindTitle: "解绑设备",
        unbindSuccess: "已解绑 {{name}}",
        unbindFailed: "解绑失败",
        toastSaveFailed: "保存失败",
        toastSaved: "设置已保存",
        settings: {
          pollLabel: "兜底轮询间隔",
          pollDesc: "默认 90 秒；服务端有推送时会立即拉取",
          pollOption: "{{seconds}} 秒",
          backendLabel: "剪贴板后端",
          backendDesc: "自动优先 Wayland，其次 X11（xclip）",
          backendAuto: "自动",
          backendWayland: "Wayland（wl-clipboard）",
          backendX11: "X11（xclip）",
          deviceLabel: "设备名称",
          deviceDesc: "手机上显示的 Deck 名称",
          save: "保存设置",
          selfCheck: "环境自检",
          checking: "检查中...",
          selfCheckOk: "自检通过，未发现问题",
          restart: "重启同步服务",
          log: "读取服务日志",
          advanced: "高级",
          backendActive: "当前后端：{{backend}}",
          binaryPath: "组件路径：{{path}}",
          pollActive: "轮询间隔：{{seconds}} 秒",
          deliveryLabel: "文本投递：{{mode}}",
          deliverySystemXclip: "系统 xclip（X11 剪贴板）",
          deliveryXsel: "内置 xclip 适配器 → xsel",
          deliveryKlipper: "内置 xclip 适配器 → Klipper",
          deliveryWl: "内置 xclip 适配器 → wl-clipboard",
          deliverySteamClient: "内置 xclip 适配器 → Steam 客户端剪贴板（QAM）",
        },
      },
      portSettings: {
        title: "端口设置",
        portLabel: "端口号",
      },
    },
  },
  "en-US": {
    translation: {
      common: {
        init: "Initializing...",
        settings: "Settings",
        saving: "Saving...",
        savePort: "Save Port",
        copyFailedTitle: "Copy Failed",
        copyFailedBody: "Unable to copy text to clipboard, please copy manually",
      },
      service: {
        label: "File Transfer Service",
        status: {
          switching: "Switching...",
          running: "Running",
          stopped: "Stopped",
        },
      },
      access: {
        title: "Access",
        qrAria: "QR: {{url}}",
        urlAria: "Server URL",
      },
      transfer: {
        title: "Transfer History",
        none: "No active transfers",
        sent: "Transferred: {{size}}",
        speed: "Speed: {{speed}}/s",
        remaining: "Remaining: {{time}}",
        copy: {
          ready: "Copy to Clipboard",
          copying: "Copying...",
          success: "Copied",
        },
      },
      toasts: {
        serviceStartedTitle: "Service Started",
        serviceStartedBody: "File transfer service started successfully",
        startFailedTitle: "Start Failed",
        startFailedBody: "Unable to start service",
        serviceStoppedTitle: "Service Stopped",
        serviceStoppedBody: "File transfer service stopped",
        stopFailedTitle: "Stop Failed",
        stopFailedBody: "Unable to stop service",
        toggleFailedTitle: "Operation Failed",
        toggleFailedBody: "Error while toggling service state",
        settingsFailedTitle: "Settings Failed",
        autoCopyFailedBody: "Unable to update auto-copy setting",
        promptPathFailedBody: "Unable to update upload path setting",
        preventSleepFailedBody: "Unable to update sleep prevention setting",
        languageFailedBody: "Unable to update language setting",
        downloadDirUpdatedTitle: "Download directory updated",
        downloadDirFailedBody: "Unable to update download directory",
        filePickerFailedBody: "Unable to open file picker",
        portInvalidTitle: "Invalid Port",
        portInvalidBody: "Please enter an integer port between 1 and 65535",
        portUpdatedTitle: "Port updated",
        portUpdatedBody: "Current port: {{port}}",
        portUpdateFailedBody: "Unable to update port",
      },
      ui: {
        title: "Interface",
        showQr: {
          label: "Show QR Code",
          description: "Show QR code on home screen",
        },
        showUrl: {
          label: "Show URL",
          description: "Show access URL on home screen",
        },
        showTransfer: {
          label: "Show Transfer History",
          description: "Show transfer status on home screen",
        },
        language: {
          label: "Language",
          description: "Choose UI language",
          auto: "Auto (System)",
        },
      },
      transferSettings: {
        title: "Transfer",
        text: {
          title: "Text Transfer",
          autoCopyLabel: "Auto Copy Text",
          autoCopyDesc: "Automatically copy received text to clipboard",
        },
        file: {
          title: "File Transfer",
          promptPathLabel: "Choose Path Before Upload",
          promptPathDesc: "Choose a destination before each upload",
          preventSleepLabel: "Keep Device Awake While Downloading",
          preventSleepDesc: "Prevent system sleep during file transfers",
          currentDir: "Current download directory: {{path}}",
          chooseDir: "Choose download directory",
          unset: "Not set",
        },
      },
      wetype: {
        title: "WeType (WeChat IME)",
        enableLabel: "Enable clipboard sync",
        pairLabel: "Pairing code",
        pairHint: "In the mobile WeType app open Cross-device paste and show the code, then enter it below",
        pairButton: "Pair",
        pairing: "Waiting for phone confirmation...",
        pairInvalid: "Enter the 6-digit pairing code",
        pairTimeout: "Pairing timed out, please generate a new code",
        pairSuccessTitle: "Paired",
        pairSuccessBody: "Linked to {{name}}",
        pairUnknownDevice: "new device",
        status: {
          unavailable: "Sync component not installed",
          disabled: "Disabled",
          starting: "Starting...",
          runningPaired: "Running · {{count}} device(s) linked",
          runningUnpaired: "Running · no device linked",
          error: "Sync service error",
        },
        syncNow: "Sync now",
        syncing: "Syncing...",
        syncTitle: "Clipboard sync",
        syncDone: "Pulled the latest content from the server",
        syncNoChange: "Nothing new on the server",
        syncFailed: "Sync failed",
        copiedTitle: "WeType clipboard",
        copiedBody: "Copied to the Steam clipboard ({{count}} chars)",
        lastSync: "Last sync: {{time}}",
        neverSynced: "Never synced",
        unbind: "Unbind",
        unbindTitle: "Unbind device",
        unbindSuccess: "Unbound {{name}}",
        unbindFailed: "Unbind failed",
        toastSaveFailed: "Save failed",
        toastSaved: "Settings saved",
        settings: {
          pollLabel: "Fallback poll interval",
          pollDesc: "Default 90 s; pushes still trigger an immediate pull",
          pollOption: "{{seconds}} s",
          backendLabel: "Clipboard backend",
          backendDesc: "Auto prefers Wayland, then X11 (xclip)",
          backendAuto: "Auto",
          backendWayland: "Wayland (wl-clipboard)",
          backendX11: "X11 (xclip)",
          deviceLabel: "Device name",
          deviceDesc: "Name shown on the phone",
          save: "Save settings",
          selfCheck: "Environment check",
          checking: "Checking...",
          selfCheckOk: "No problems found",
          restart: "Restart sync service",
          log: "Read service log",
          advanced: "Advanced",
          backendActive: "Active backend: {{backend}}",
          binaryPath: "Component path: {{path}}",
          pollActive: "Poll interval: {{seconds}} s",
          deliveryLabel: "Text delivery: {{mode}}",
          deliverySystemXclip: "system xclip (X11 clipboard)",
          deliveryXsel: "bundled xclip adapter -> xsel",
          deliveryKlipper: "bundled xclip adapter -> Klipper",
          deliveryWl: "bundled xclip adapter -> wl-clipboard",
          deliverySteamClient: "bundled xclip adapter -> Steam client clipboard (QAM)",
        },
      },
      portSettings: {
        title: "Port",
        portLabel: "Port",
      },
    },
  },
};

let i18nInitialized = false;

export const loadTranslations = async (language?: string) => {
  const browserLanguage = typeof navigator !== "undefined" && navigator.language ? navigator.language : "en-US";
  const initialLanguage = language && language !== "auto" ? language : browserLanguage;
  if (!i18nInitialized) {
    await i18n
      .use(initReactI18next)
      .init({
        resources,
        lng: initialLanguage,
        fallbackLng: {
          zh: ["zh-CN"],
          en: ["en-US"],
          default: ["en-US"],
        },
        load: "languageOnly",
        interpolation: { escapeValue: false },
      });
    i18nInitialized = true;
    return;
  }
  await i18n.changeLanguage(initialLanguage);
};

export const changeLanguage = async (language: string) => {
  const browserLanguage = typeof navigator !== "undefined" && navigator.language ? navigator.language : "en-US";
  const target = !language || language === "auto" ? browserLanguage : language;
  await i18n.changeLanguage(target);
};

export const getSupportedLanguages = () => Object.keys(resources);

export default i18n;
