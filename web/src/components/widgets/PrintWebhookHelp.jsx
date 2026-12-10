import React, { useState } from 'react';
import { CopyButton, Disclosure } from '../editor/controls';
import { useForm } from '../editor/formContext';
import { normalizePrintWebhookEndpointPath } from '../../utils';

const originOf = () => (typeof window !== 'undefined' ? window.location.origin : 'http://pc-1.local');

const endpointUrl = (root, moduleName) => {
  const path =
    normalizePrintWebhookEndpointPath(root?.endpoint_path) || normalizePrintWebhookEndpointPath(moduleName) || 'your-endpoint';
  return `${originOf()}/hook/${path}`;
};

/** The full address senders post to, with Copy. The field below edits its ending. */
export const EndpointAddress = ({ label = 'Address' }) => {
  const { root, moduleName } = useForm();
  const url = endpointUrl(root, moduleName);
  return (
    <div className='f'>
      <span className='f-l'>{label}</span>
      <div className='addr f-c'>
        <code>{url}</code>
        <CopyButton text={url} />
      </div>
    </div>
  );
};

/** How to send something: one guide, an example per kind, one Copy button. */
export const PrintWebhookGuide = ({ title = 'How to send something', openAtFirst = false }) => {
  const { root, moduleName } = useForm();
  const [tab, setTab] = useState('Markdown');
  const url = endpointUrl(root, moduleName);
  const auth = root?.token ? `  -H 'Authorization: Bearer YOUR_TOKEN' \\\n` : '';

  const examples = {
    Markdown: `curl -X POST '${url}?wait=true' \\
${auth}  -H 'Content-Type: text/markdown' \\
  --data-binary '# Shop day
- [ ] Glue up the case sides
- [ ] Order more paper'`,
    JSON: `curl -X POST '${url}' \\
${auth}  -H 'Content-Type: application/json' \\
  -d '{
  "title": "Front Door",
  "subtitle": "Motion detected",
  "items": [
    { "type": "text", "text": "Someone is at the front door." },
    { "type": "image_url", "url": "https://example.com/snapshot.jpg" }
  ]
}'`,
    Text: `curl -X POST '${url}' \\
${auth}  -H 'Content-Type: text/plain' \\
  --data 'Package delivered at the front door.'`,
    Image: `curl -X POST '${url}' \\
${auth}  -H 'Content-Type: image/png' \\
  --data-binary @snapshot.png`,
  };

  return (
    <Disclosure title={title} summary='Examples for Markdown, JSON, text and pictures' defaultOpen={openAtFirst}>
      <div className='tabs' role='tablist'>
        {Object.keys(examples).map((name) => (
          <button key={name} type='button' role='tab' aria-selected={tab === name} className={tab === name ? 'on' : ''} onClick={() => setTab(name)}>
            {name}
          </button>
        ))}
      </div>
      <pre className='code' role='tabpanel'>
        {examples[tab]}
        <CopyButton text={examples[tab]} />
      </pre>
      <p className='gfoot'>
        {root?.token ? 'Replace YOUR_TOKEN with the token above. ' : ''}Add <code>?wait=true</code> to hear back once it prints. AI agents can
        read the{' '}
        <a href={`${originOf()}/agents.txt`} target='_blank' rel='noreferrer'>
          agent guide
        </a>{' '}
        to print here on their own.
      </p>
    </Disclosure>
  );
};
