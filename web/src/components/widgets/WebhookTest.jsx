import React, { useState } from 'react';
import Icon from '../editor/icons';
import { adminAuthFetch } from '../../lib/adminAuthFetch';

/** "Try it": fetch the address now and show what would print, right under the button. */
const WebhookTest = ({ formData = {} }) => {
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState(null);

  const run = async () => {
    setTesting(true);
    setResult(null);
    try {
      const response = await adminAuthFetch('/api/webhook/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(formData),
      });
      const data = await response.json();
      setResult(data);
      // PC-1 keeps this answer for the receipt preview at the top; redraw it.
      if (data?.success) window.dispatchEvent(new Event('pc1:preview-refresh'));
    } catch (error) {
      setResult({ success: false, error: error.message });
    } finally {
      setTesting(false);
    }
  };

  return (
    <div className='f'>
      <button type='button' className='ed-btn' onClick={run} disabled={testing || !formData.url}>
        <Icon name='arrows-clockwise' />
        {testing ? 'Trying…' : 'Try it'}
      </button>
      {result ? (
        result.success ? (
          <div className='res' aria-live='polite'>
            <small>
              What would print{result.json_path ? `, from ${result.json_path}` : ''}
              {result.status_code ? ` · HTTP ${result.status_code}` : ''}
            </small>
            {result.content_type === 'image' && result.preview_data_url ? (
              <img src={result.preview_data_url} alt='The picture that would print' />
            ) : (
              <pre>{result.content}</pre>
            )}
          </div>
        ) : (
          <div className='res bad' aria-live='polite'>
            <small>That didn’t work</small>
            <pre>{result.error}</pre>
            {result.raw_response ? (
              <details>
                <summary className='f-h' style={{ cursor: 'pointer', margin: '6px 0 0' }}>
                  What came back
                </summary>
                <pre>{result.raw_response}</pre>
              </details>
            ) : null}
          </div>
        )
      ) : null}
    </div>
  );
};

export default WebhookTest;
