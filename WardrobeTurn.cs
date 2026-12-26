using System;
using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

// Local, session-specific transport shared with wardrobe_turn.py. Only the
// newest camera state is relevant. Blender never has to drain an input queue.
public sealed class WardrobeTurn : IDisposable {
    const int Header = 160, Main = 574*756*4, Detail = 256*256*4;
    readonly MemoryMappedFile file;
    readonly MemoryMappedViewAccessor map;
    readonly EventWaitHandle wake;
    readonly int[] offsets = {Header, Header+2*Main, Header+2*Main+2*Detail, Header+2*Main+4*Detail};
    readonly int[] seen = new int[4];
    readonly byte[] scratch = new byte[Main];
    readonly WriteableBitmap[] images = new WriteableBitmap[4];
    int request;
    readonly System.Diagnostics.Stopwatch clock = new System.Diagnostics.Stopwatch();
    readonly Timer timer;
    readonly object playback = new object();
    int first, count, stride, last;
    double rate;
    public long ElapsedMilliseconds { get { return clock.ElapsedMilliseconds; } }
    public string Name {get; private set;}
    public int Frames {get; private set;}

    public WardrobeTurn() {
        Name = "BPView" + Guid.NewGuid().ToString("N");
        file = MemoryMappedFile.CreateNew(Name, Header + 2*(Main + 3*Detail));
        map = file.CreateViewAccessor();
        wake = new EventWaitHandle(false, EventResetMode.AutoReset, Name+"Wake");
        for (int i=0; i<4; ++i)
            images[i] = new WriteableBitmap(i==0 ? 574 : 256, i==0 ? 756 : 256,
                                            96,96,PixelFormats.Bgra32,null);
        View(0,1,0,0,2,0,0,0,0,0);
        timer = new Timer(Advance, null, Timeout.Infinite, Timeout.Infinite);
        CompositionTarget.Rendering += Present;
    }

    public BitmapSource Image(int i) { return images[i]; }
    // Stop also cancels pre-rendering while the previous preview is pending.
    public void PreparePlayback() { map.Write(136, 1); }
    public bool NativeRate { get { return map.ReadInt32(140) != 0; } }
    public int Displayed { get; private set; }
    public void Seek(int frame) {
        map.Write(96,frame);
        Notify();
    }
    // Only write to the mailbox here. WPF and bitmap updates stay on the
    // dispatcher, even when the dispatcher is busy handling mouse input.
    public void Play(int start, int samples, double fps) {
        lock (playback) {
            first = last = start;
            count = samples;
            rate = fps;
            stride = NativeRate ? 1 : Math.Max(1, (int)Math.Round(rate / 30));
            clock.Restart();
            timer.Change(0, 8);
        }
    }
    public void Stop() {
        lock (playback) {
            timer.Change(Timeout.Infinite, Timeout.Infinite);
            clock.Stop();
            map.Write(136, 0);
        }
    }
    void Advance(object state) {
        lock (playback) {
            if (!clock.IsRunning) return;
            int sample = (int)((first + Math.Floor(clock.Elapsed.TotalSeconds * rate)) % count);
            sample -= sample % stride;
            if (sample == last) return;
            last = sample;
            Seek(sample);
        }
    }
    public void Notify() { wake.Set(); }

    public BitmapSource Framing(int width, int height) {
        if (width <= 0 || height <= 0 || (long)width*height > Main/4)
            throw new ArgumentOutOfRangeException("width");
        if (images[0].PixelWidth != width || images[0].PixelHeight != height) {
            images[0] = new WriteableBitmap(width,height,96,96,PixelFormats.Bgra32,null);
            // A rapid round trip can coalesce into no camera change in Blender.
            // Let Present reuse the current matching page in that case.
            seen[0] = 0;
        }
        map.Write(0, ++request);
        Thread.MemoryBarrier();
        map.Write(128,width);
        map.Write(132,height);
        Thread.MemoryBarrier();
        map.Write(0, ++request);
        Notify();
        return images[0];
    }

    public void Aim(double yaw, double pitch, double roll, double x, double y) {
        map.Write(0, ++request);
        Thread.MemoryBarrier();
        map.Write(108, (float)yaw);
        map.Write(112, (float)pitch);
        map.Write(116, (float)roll);
        map.Write(120, (float)x);
        map.Write(124, (float)y);
        Thread.MemoryBarrier();
        map.Write(0, ++request);
        Notify();
    }

    public void View(double angle, double zoom, double x, double y, int light,
                     double head, double left, double right, double pitch, double heading) {
        // A reader retries if a new write starts during its snapshot.
        map.Write(0, ++request);
        Thread.MemoryBarrier();
        map.Write(4,light);
        map.Write(8,angle);
        map.Write(16,zoom);
        map.Write(24,x);
        map.Write(32,y);
        map.Write(40,head);
        map.Write(48,left);
        map.Write(56,right);
        // 64..79 are the four frame counters written by Blender.
        map.Write(80,pitch);
        map.Write(88,heading);
        Thread.MemoryBarrier();
        map.Write(0, ++request);
        Notify();
    }

    public void Present(object sender, EventArgs args) {
        if (clock.IsRunning) Advance(null);
        for (int i=0; i<4; ++i) {
            int version = map.ReadInt32(64+4*i);
            if (version == seen[i]) continue;
            var image = images[i];
            int bytes = i==0 ? Main : Detail;
            int address = offsets[i] + (version & 1)*bytes;
            // The view spans the entire mapping, starting at offset zero.
            Thread.MemoryBarrier();
            // A previous aspect can still be in flight. Its row stride may
            // differ even if it has exactly the same number of pixels.
            int format = 144 + 8*(version & 1);
            if (i == 0 && (map.ReadInt32(format) != image.PixelWidth ||
                           map.ReadInt32(format+4) != image.PixelHeight)) continue;
            Marshal.Copy(IntPtr.Add(map.SafeMemoryMappedViewHandle.DangerousGetHandle(),address),
                         scratch,0,image.PixelWidth*image.PixelHeight*4);
            Thread.MemoryBarrier();
            int sample = map.ReadInt32(100+4*(version & 1));
            if (version != map.ReadInt32(64+4*i)) continue;
            // A draw already in flight when Pause/Seek was pressed must
            // not replace the frame that the player has just selected.
            if (i == 0 && !clock.IsRunning && sample != map.ReadInt32(96)) continue;
            image.WritePixels(new Int32Rect(0,0,image.PixelWidth,image.PixelHeight),scratch,4*image.PixelWidth,0);
            seen[i] = version;
            if (i==0) { Displayed = sample; Frames++; }
        }
    }

    public void Dispose() {
        Stop();
        timer.Dispose();
        CompositionTarget.Rendering -= Present;
        wake.Dispose();
        map.Dispose();
        file.Dispose();
    }
}
