import { createRequire } from "node:module";
import type { MacSelectionNative, PasteboardSnapshot } from "./macSelectionCapturePort";

const require = createRequire(import.meta.url);

type MacDesktopNative = MacSelectionNative & {
  readTitle(): string | null;
  requestScreenAccess(): boolean;
  close(): void;
};

let shared: MacDesktopNative | undefined;

/** 主进程第一次实际采集时才加载系统库。没有窗口轮询、常驻辅助进程或 AppleScript。 */
export function getMacDesktopNative(): MacDesktopNative {
  return shared ??= createMacDesktopNative();
}

/**
 * 使用项目已有的 Koffi 调用 Apple 公共框架。显式声明 objc_msgSend 的每个签名，
 * 包括 arm64 上固定参数与可变参数不同的调用约定。命名粘贴板可以完全隔离于系统通用粘贴板。
 */
export function createMacDesktopNative(pasteboardName?: string): MacDesktopNative {
  const { load } = require("koffi") as typeof import("koffi");
  const objc = load("/usr/lib/libobjc.A.dylib");
  load("/System/Library/Frameworks/AppKit.framework/AppKit");
  const cg = load("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics");
  const cf = load("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation");
  const releaseCF = cf.func("void CFRelease(void *)");
  const windowList = cg.func("void *CGWindowListCopyWindowInfo(uint32_t, uint32_t)");
  const flags = cg.func("uint64_t CGEventSourceFlagsState(int32_t)");
  const keyEvent = cg.func("void *CGEventCreateKeyboardEvent(void *, uint16_t, bool)");
  const setFlags = cg.func("void CGEventSetFlags(void *, uint64_t)");
  const post = cg.func("void CGEventPostToPid(int32_t, void *)");
  const requestScreen = cg.func("bool CGRequestScreenCaptureAccess()");
  const cls = objc.func("void *objc_getClass(const char *)");
  const sel = objc.func("void *sel_registerName(const char *)");
  const method = (result: string, ...args: string[]) =>
    objc.func("objc_msgSend", result, ["void *", "void *", ...args]);
  const object = method("void *");
  const objectFor = method("void *", "void *");
  const atIndex = method("void *", "unsigned long");
  const sendVoid = method("void");
  const addObject = method("void", "void *");
  const integer = method("long");
  const int32 = method("int32_t");
  const asUtf8 = method("str");
  const fromUtf8 = method("void *", "str");
  const fromBytes = method("void *", "void *", "unsigned long");
  const getBytes = method("void", "void *", "unsigned long");
  const setData = method("bool", "void *", "void *");
  const writeObjects = method("bool", "void *");
  const ns = (text: string) => fromUtf8(cls("NSString"), sel("stringWithUTF8String:"), text);
  const string = (value: bigint | null): string => value ? asUtf8(value, sel("UTF8String")) ?? "" : "";
  const get = (receiver: bigint, name: string) => object(receiver, sel(name));
  const items = (list: bigint | null): bigint[] => Array.from(
    { length: list ? Number(integer(list, sel("count"))) : 0 },
    (_, index) => atIndex(list, sel("objectAtIndex:"), index)
  );
  const frontmost = () => get(get(cls("NSWorkspace"), "sharedWorkspace"), "frontmostApplication");
  const board = () => pasteboardName === undefined
    ? get(cls("NSPasteboard"), "generalPasteboard")
    : objectFor(cls("NSPasteboard"), sel("pasteboardWithName:"), ns(pasteboardName));

  // 每个公开调用在自己的一次同步自动释放池内完成。JS 只保留值和 Buffer，不跨 await 持有 ObjC 指针。
  function withPool<T>(fn: () => T): T {
    const pool = get(cls("NSAutoreleasePool"), "new");
    try {
      return fn();
    } finally {
      sendVoid(pool, sel("drain"));
    }
  }

  function readTitle(): string | null {
    const application = frontmost();
    if (!application) return null;
    const pid = int32(application, sel("processIdentifier"));
    const fallback = string(get(application, "localizedName")).trim() || null;
    // kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements，按从前到后的顺序返回。
    const windows = windowList(1 | 16, 0);
    if (!windows) return fallback;
    try {
      const ownerKey = ns("kCGWindowOwnerPID");
      const layerKey = ns("kCGWindowLayer");
      const titleKey = ns("kCGWindowName");
      const lookup = sel("objectForKey:");
      for (const window of items(windows)) {
        if (int32(objectFor(window, lookup, ownerKey), sel("intValue")) !== pid) continue;
        if (int32(objectFor(window, lookup, layerKey), sel("intValue")) !== 0) continue;
        const title = string(objectFor(window, lookup, titleKey)).trim();
        if (title) return title;
      }
      return fallback;
    } finally {
      releaseCF(windows);
    }
  }

  function snapshot(): PasteboardSnapshot {
    const current = get(board(), "pasteboardItems");
    if (!current) throw new Error("macOS pasteboard unavailable");
    return items(current).map(item => items(get(item, "types")).map(type => {
      const bytes = objectFor(item, sel("dataForType:"), type);
      // 延迟提供的格式若无法取回就放弃复制，不能把原剪贴板降级成只有文本的一项。
      if (!bytes) throw new Error("macOS pasteboard format unavailable");
      const data = Buffer.allocUnsafe(Number(integer(bytes, sel("length"))));
      if (data.length) getBytes(bytes, sel("getBytes:length:"), data, data.length);
      return { type: string(type), data };
    }));
  }

  function write(snapshot: PasteboardSnapshot, expectedChangeCount?: number): void {
    const list = get(cls("NSMutableArray"), "array");
    for (const formats of snapshot) {
      const item = get(cls("NSPasteboardItem"), "new");
      try {
        for (const { type, data } of formats) {
          const bytes = fromBytes(cls("NSData"), sel("dataWithBytes:length:"), data, data.length);
          if (!setData(item, sel("setData:forType:"), bytes, ns(type))) {
            throw new Error("macOS pasteboard format restore failed");
          }
        }
        addObject(list, sel("addObject:"), item);
      } finally {
        sendVoid(item, sel("release"));
      }
    }
    const target = board();
    // 准备多项图片或富文本数据可能耗时，真正清空前再次核对，避免覆盖用户在此期间的新复制。
    if (expectedChangeCount !== undefined && Number(integer(target, sel("changeCount"))) !== expectedChangeCount) return;
    integer(target, sel("clearContents"));
    if (snapshot.length && !writeObjects(target, sel("writeObjects:"), list)) {
      throw new Error("macOS pasteboard restore failed");
    }
  }

  return {
    readTitle: () => withPool(readTitle),
    requestScreenAccess: () => Boolean(requestScreen()),
    frontmostPid: () => withPool(() => Number(int32(frontmost(), sel("processIdentifier")))),
    modifiersDown: () => (Number(flags(0)) & 0x1e0000) !== 0, // Shift、Control、Option、Command
    postCopy(pid) {
      // kVK_ANSI_C + kCGEventFlagMaskCommand。定向发送给原前台进程，避免误投到刚切换的其他应用。
      const down = keyEvent(null, 8, true);
      const up = keyEvent(null, 8, false);
      try {
        if (!down || !up) throw new Error("macOS copy event unavailable");
        for (const event of [down, up]) {
          setFlags(event, 1 << 20);
          post(pid, event);
        }
      } finally {
        if (down) releaseCF(down);
        if (up) releaseCF(up);
      }
    },
    pasteboard: {
      changeCount: () => withPool(() => Number(integer(board(), sel("changeCount")))),
      snapshot: () => withPool(snapshot),
      write: (formats, expectedChangeCount) => withPool(() => write(formats, expectedChangeCount)),
      fileUrls: () => withPool(() => {
        const fileUrl = ns("public.file-url");
        return items(get(board(), "pasteboardItems"))
          .map(item => string(objectFor(item, sel("stringForType:"), fileUrl)))
          .filter(Boolean);
      })
    },
    close() {
      if (pasteboardName !== undefined) withPool(() => sendVoid(board(), sel("releaseGlobally")));
    }
  };
}
