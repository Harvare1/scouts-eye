// Only the explicitly selected browser tab. Never capture audio, a window or the desktop.
export async function matchTab() {
  const media = navigator.mediaDevices;
  if (!media?.getDisplayMedia) throw Error('Öppna sidan i Chrome eller Edge på datorn för att dela matchfliken.');
  const stream = await media.getDisplayMedia({
    video: {displaySurface:'browser'}, audio:false, selfBrowserSurface:'exclude',
    surfaceSwitching:'exclude', monitorTypeSurfaces:'exclude',
  });
  if (stream.getVideoTracks()[0]?.getSettings().displaySurface !== 'browser') {
    stream.getTracks().forEach(track => track.stop());
    throw Error('Välj enbart webbläsarfliken med matchen. Ingen bild har sparats.');
  }
  return stream;
}

export function grabFrame(video) {
  if (!video.videoWidth || !video.videoHeight || video.readyState < 2) throw Error('Vänta tills matchen syns.');
  const canvas = document.createElement('canvas');
  canvas.width = 768; canvas.height = 432;
  const ctx = canvas.getContext('2d');
  const scale = Math.min(768/video.videoWidth,432/video.videoHeight);
  const w = video.videoWidth*scale, h = video.videoHeight*scale;
  ctx.drawImage(video,(768-w)/2,(432-h)/2,w,h);
  return canvas.toDataURL('image/jpeg',.78).split(',')[1];
}

export async function capture(video, clip, progress) {
  const track = video.srcObject.getVideoTracks()[0];
  const frames = [];
  const start = performance.now();
  for (let i=0; i<(clip.end-clip.start)*2; i++) {
    const due = start + i*500;
    await new Promise(resolve => setTimeout(resolve, Math.max(0,due-performance.now())));
    if (track.readyState !== 'live' || track.muted || video.paused || document.hidden ||
        performance.now()-due > 400) {
      throw Error('Bildurvalet avbröts. Håll Andrablicken öppen och kontrollera att matchen spelas.');
    }
    frames.push(grabFrame(video));
    progress(Math.ceil(clip.end-clip.start-i/2));
  }
  if (new Set(frames).size < 2) throw Error('Ingen rörelse syns. Kontrollera uppspelning och tillstånd.');
  return frames;
}
