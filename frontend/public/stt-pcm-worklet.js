class SttPcm16Processor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.sourcePosition = 0;
  }

  process(inputs) {
    const input = inputs[0]?.[0];
    if (!input?.length) return true;
    const ratio = sampleRate / 16000;
    const output = [];
    while (this.sourcePosition < input.length) {
      const left = Math.floor(this.sourcePosition);
      const right = Math.min(input.length - 1, left + 1);
      const fraction = this.sourcePosition - left;
      const sample = input[left] + (input[right] - input[left]) * fraction;
      output.push(Math.max(-1, Math.min(1, sample)));
      this.sourcePosition += ratio;
    }
    this.sourcePosition -= input.length;
    const pcm = new Int16Array(output.length);
    for (let index = 0; index < output.length; index += 1) {
      pcm[index] = output[index] < 0 ? output[index] * 32768 : output[index] * 32767;
    }
    this.port.postMessage(pcm.buffer, [pcm.buffer]);
    return true;
  }
}

registerProcessor("stt-pcm16-processor", SttPcm16Processor);
