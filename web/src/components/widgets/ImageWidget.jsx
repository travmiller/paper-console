import React, { useCallback, useEffect, useRef, useState } from 'react';
import Icon from '../editor/icons';

const PAPER_DOTS = 384; // printable width in dots

const SHAPES = [
  { value: 'original', label: 'Original', ratio: null },
  { value: '1:1', label: 'Square', ratio: 1 },
  { value: '4:3', label: 'Landscape (4:3)', ratio: 4 / 3 },
  { value: '3:4', label: 'Portrait (3:4)', ratio: 3 / 4 },
  { value: '16:9', label: 'Wide (16:9)', ratio: 16 / 9 },
  { value: '9:16', label: 'Tall (9:16)', ratio: 9 / 16 },
];

/** Floyd–Steinberg to black and white, the same way the printer's code (PIL) does it. */
const ditherInPlace = (imageData) => {
  const { data, width, height } = imageData;
  const lum = new Float32Array(width * height);
  for (let i = 0; i < width * height; i += 1) {
    const o = i * 4;
    const alpha = data[o + 3] / 255;
    const l = (data[o] * 299 + data[o + 1] * 587 + data[o + 2] * 114) / 1000;
    lum[i] = l * alpha + 255 * (1 - alpha); // transparent prints as paper
  }
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const i = y * width + x;
      const old = lum[i];
      const value = old < 128 ? 0 : 255;
      const err = old - value;
      lum[i] = value;
      if (x + 1 < width) lum[i + 1] += (err * 7) / 16;
      if (y + 1 < height) {
        if (x > 0) lum[i + width - 1] += (err * 3) / 16;
        lum[i + width] += (err * 5) / 16;
        if (x + 1 < width) lum[i + width + 1] += err / 16;
      }
    }
  }
  for (let i = 0; i < width * height; i += 1) {
    const o = i * 4;
    data[o] = data[o + 1] = data[o + 2] = lum[i];
    data[o + 3] = 255;
  }
  return imageData;
};

const loadImage = (src) =>
  new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = reject;
    img.src = src;
  });

/**
 * A picture to print. Choose or drop one, then drag to place it, zoom, rotate and pick a
 * shape. The preview shows black-and-white dots, the way it will print.
 */
const ImageWidget = ({ value, onChange, uiSchema }) => {
  const accept = uiSchema?.['ui:options']?.accept || 'image/*';
  const fileInput = useRef(null);
  const canvasRef = useRef(null);
  const [over, setOver] = useState(false);
  const [source, setSource] = useState(null); // HTMLImageElement being adjusted
  const [zoom, setZoom] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [rotation, setRotation] = useState(0);
  const [shape, setShape] = useState('original');
  const drag = useRef(null);
  const [loaded, setSaved] = useState(null); // the stored picture, shown when not adjusting
  const saved = value ? loaded : null;

  const editing = Boolean(source);

  // Show the stored picture as dots.
  useEffect(() => {
    let alive = true;
    if (!editing && value && value.startsWith('data:image')) {
      loadImage(value)
        .then((img) => alive && setSaved(img))
        .catch(() => alive && setSaved(null));
    }
    return () => {
      alive = false;
    };
  }, [value, editing]);

  const naturalHeight = source ? (PAPER_DOTS * source.naturalHeight) / source.naturalWidth : 0;
  const ratio = SHAPES.find((s) => s.value === shape)?.ratio;
  const frameHeight = Math.max(1, Math.round(ratio ? PAPER_DOTS / ratio : naturalHeight || 256));

  /** Draw the picture as placed, on white, at print size. */
  const compose = useCallback(() => {
    const canvas = document.createElement('canvas');
    canvas.width = PAPER_DOTS;
    canvas.height = frameHeight;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.save();
    ctx.translate(offset.x + PAPER_DOTS / 2, offset.y + naturalHeight / 2);
    ctx.rotate((rotation * Math.PI) / 180);
    ctx.scale(zoom, zoom);
    ctx.drawImage(source, -PAPER_DOTS / 2, -naturalHeight / 2, PAPER_DOTS, naturalHeight);
    ctx.restore();
    return canvas;
  }, [frameHeight, naturalHeight, offset, rotation, zoom, source]);

  // Redraw the dot preview whenever the placement changes.
  useEffect(() => {
    const target = canvasRef.current;
    if (!target) return;
    let frame = requestAnimationFrame(() => {
      let drawn;
      if (source) {
        drawn = compose();
      } else if (saved) {
        drawn = document.createElement('canvas');
        drawn.width = PAPER_DOTS;
        drawn.height = Math.max(1, Math.round((PAPER_DOTS * saved.naturalHeight) / saved.naturalWidth));
        const ctx = drawn.getContext('2d');
        ctx.fillStyle = '#fff';
        ctx.fillRect(0, 0, drawn.width, drawn.height);
        ctx.drawImage(saved, 0, 0, drawn.width, drawn.height);
      } else {
        return;
      }
      target.width = drawn.width;
      target.height = drawn.height;
      const ctx = target.getContext('2d');
      const pixels = drawn.getContext('2d').getImageData(0, 0, drawn.width, drawn.height);
      ctx.putImageData(ditherInPlace(pixels), 0, 0);
    });
    return () => cancelAnimationFrame(frame);
  }, [source, saved, compose]);

  // Save the placed picture (undithered; the printer does its own dots) shortly after changes.
  useEffect(() => {
    if (!source) return undefined;
    const handle = setTimeout(() => onChange(compose().toDataURL('image/png')), 300);
    return () => clearTimeout(handle);
  }, [source, compose, onChange]);

  const startWith = async (src) => {
    try {
      const img = await loadImage(src);
      setZoom(1);
      setOffset({ x: 0, y: 0 });
      setRotation(0);
      setShape('original');
      setSource(img);
    } catch {
      // not an image we can read
    }
  };

  const readFile = (file) => {
    if (!file || !file.type.startsWith('image/')) return;
    const reader = new FileReader();
    reader.onload = (event) => typeof event.target?.result === 'string' && startWith(event.target.result);
    reader.readAsDataURL(file);
  };

  const onPointerDown = (event) => {
    if (!source) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    const scale = event.currentTarget.getBoundingClientRect().width / PAPER_DOTS;
    drag.current = { x: event.clientX, y: event.clientY, start: offset, scale };
  };
  const onPointerMove = (event) => {
    if (!drag.current) return;
    const { x, y, start, scale } = drag.current;
    setOffset({ x: start.x + (event.clientX - x) / scale, y: start.y + (event.clientY - y) / scale });
  };
  const onPointerUp = () => {
    drag.current = null;
  };

  const chooser = (
    <input
      ref={fileInput}
      type='file'
      accept={accept}
      hidden
      onChange={(event) => {
        readFile(event.target.files?.[0]);
        event.target.value = '';
      }}
    />
  );

  if (!editing && !saved) {
    return (
      <>
        {chooser}
        <div
          className={`drop${over ? ' over' : ''}`}
          role='button'
          tabIndex={0}
          onClick={() => fileInput.current?.click()}
          onKeyDown={(event) => (event.key === 'Enter' || event.key === ' ') && fileInput.current?.click()}
          onDragOver={(event) => {
            event.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(event) => {
            event.preventDefault();
            setOver(false);
            readFile(event.dataTransfer.files?.[0]);
          }}
        >
          <Icon name='upload-simple' />
          <b>Choose a picture</b>
          <span>or drop a JPG or PNG here. It prints in black-and-white dots, sized to the paper.</span>
        </div>
      </>
    );
  }

  return (
    <div className='pic'>
      {chooser}
      <div
        className='pic-stage'
        style={{ width: 'min(100%, 288px)', cursor: editing ? undefined : 'default' }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
      >
        <canvas ref={canvasRef} aria-label='The picture as it will print' />
      </div>
      {editing ? (
        <>
          <p className='pic-hint'>Drag the picture to place it.</p>
          <div className='pic-ctrls'>
            <label htmlFor='pic-zoom'>Zoom</label>
            <input id='pic-zoom' type='range' min='0.2' max='4' step='0.01' value={zoom} onChange={(event) => setZoom(parseFloat(event.target.value))} />
            <label htmlFor='pic-shape'>Shape</label>
            <div className='inp sel sm'>
              <select id='pic-shape' value={shape} onChange={(event) => setShape(event.target.value)}>
                {SHAPES.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
              <Icon name='caret-down' className='ic car' />
            </div>
          </div>
          <div className='pic-row'>
            <button
              type='button'
              className='ed-btn sm'
              onClick={() => {
                setRotation((r) => (r + 90) % 360);
                setOffset({ x: 0, y: (frameHeight - naturalHeight) / 2 });
              }}
            >
              <Icon name='arrow-clockwise' />
              Rotate
            </button>
            <span style={{ display: 'flex', gap: 8 }}>
              <button type='button' className='ed-btn sm' onClick={() => fileInput.current?.click()}>
                Choose another
              </button>
              <button
                type='button'
                className='ed-btn sm'
                onClick={() => {
                  onChange(compose().toDataURL('image/png'));
                  setSource(null);
                }}
              >
                Done
              </button>
            </span>
          </div>
        </>
      ) : (
        <div className='pic-row'>
          <button type='button' className='ed-btn sm' onClick={() => value && startWith(value)}>
            Adjust
          </button>
          <span style={{ display: 'flex', gap: 8 }}>
            <button type='button' className='ed-btn sm' onClick={() => fileInput.current?.click()}>
              Choose another
            </button>
            <button type='button' className='ed-btn sm' onClick={() => onChange(undefined)}>
              <Icon name='trash' />
              Remove
            </button>
          </span>
        </div>
      )}
    </div>
  );
};

export default ImageWidget;
