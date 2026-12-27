// 作为独立文件运行，页面只允许加载本地模块。输入不离开音频线程，输出缓冲保持静音。
class Onset extends AudioWorkletProcessor {
  constructor() {
    super();
    this.armed = false;
    this.port.onmessage = () => {
      this.armed = true;
      this.port.postMessage("armed");
    };
  }

  process(inputs) {
    const block = inputs[0]?.[0];
    if (!this.armed || !block?.length) return true;
    let total = 0;
    for (let i = 0; i < block.length; i++) total += Math.abs(block[i]);
    if (total / block.length > 100 / 32768) {
      this.armed = false;
      this.port.postMessage("onset");
    }
    return true;
  }
}
registerProcessor("onset", Onset);
