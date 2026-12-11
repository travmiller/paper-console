import React, { useEffect, useRef, useState } from 'react';
import { adminAuthFetch } from '../../lib/adminAuthFetch';

const PAPER_WIDTH = 218; // px the receipt is drawn at inside the band (230 minus padding)
const BAND_MAX = 250;
const WAIT_MS = 600;

/**
 * A small render of the real receipt, redrawn by PC-1 as settings change. Online modules
 * show their last fetch, so it never waits on the internet. Tap it to see the whole thing.
 */
const ReceiptPreview = ({ module, online = false }) => {
  const [image, setImage] = useState(null); // { url, height }
  const [state, setState] = useState('loading'); // loading | ready | busy | empty | error
  const [full, setFull] = useState(false);
  const [refreshes, setRefreshes] = useState(0); // bumped when a widget fetches new data
  const latest = useRef(0);

  useEffect(() => {
    const onRefresh = () => setRefreshes((count) => count + 1);
    window.addEventListener('pc1:preview-refresh', onRefresh);
    return () => window.removeEventListener('pc1:preview-refresh', onRefresh);
  }, []);

  const payload = JSON.stringify({ id: module.id, type: module.type, name: module.name, config: module.config || {} });

  useEffect(() => {
    const request = latest.current + 1;
    latest.current = request;
    setState((current) => (current === 'ready' ? 'busy' : current));
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const response = await adminAuthFetch('/api/modules/preview', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: payload,
          signal: controller.signal,
        });
        if (request !== latest.current) return;
        if (response.status === 204) {
          setImage(null);
          setState('empty');
          return;
        }
        if (!response.ok) throw new Error(String(response.status));
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const size = await new Promise((resolve) => {
          const img = new Image();
          img.onload = () => resolve({ width: img.naturalWidth, height: img.naturalHeight });
          img.onerror = () => resolve({ width: 384, height: 0 });
          img.src = url;
        });
        if (request !== latest.current) {
          URL.revokeObjectURL(url);
          return;
        }
        setImage((previous) => {
          if (previous) URL.revokeObjectURL(previous.url);
          return { url, height: (size.height * PAPER_WIDTH) / (size.width || 384) };
        });
        setState('ready');
      } catch (error) {
        if (error.name === 'AbortError' || request !== latest.current) return;
        setState('error');
      }
    }, WAIT_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [payload, refreshes]);

  useEffect(() => () => image && URL.revokeObjectURL(image.url), [image]);

  useEffect(() => {
    if (!full) return undefined;
    const onKey = (event) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        setFull(false);
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [full]);

  const tall = image && image.height > BAND_MAX - 16;
  const message =
    state === 'error'
      ? 'Couldn’t draw a preview right now.'
      : state === 'empty'
        ? 'Nothing prints with these settings.'
        : 'Drawing the receipt…';

  return (
    <div className='ed-pv'>
      {image && state !== 'error' && state !== 'empty' ? (
        <button
          type='button'
          className={`ed-pv-paper${tall ? ' tall' : ''}${state === 'busy' ? ' busy' : ''}`}
          onClick={() => setFull(true)}
          aria-label='See the whole receipt'
        >
          <img src={image.url} alt='The receipt as it will print' />
        </button>
      ) : (
        <div className='ed-pv-paper' style={{ cursor: 'default' }}>
          <div className='ed-pv-empty'>{message}</div>
        </div>
      )}
      <div className='ed-pv-cap'>
        <span>{state === 'busy' ? 'Updating…' : online ? 'Preview · uses the last fetch' : 'Preview · updates as you go'}</span>
        {image && state !== 'error' && state !== 'empty' ? (
          <button type='button' className='lnk' onClick={() => setFull(true)}>
            See it all
          </button>
        ) : null}
      </div>
      {full && image ? (
        <div className='ed-full' role='dialog' aria-modal='true' aria-label='Whole receipt' onClick={() => setFull(false)}>
          <button type='button' className='ed-btn sm' onClick={() => setFull(false)}>
            Close
          </button>
          <div className='ed-full-paper'>
            <img src={image.url} alt='The whole receipt as it will print' />
          </div>
        </div>
      ) : null}
    </div>
  );
};

export default ReceiptPreview;
