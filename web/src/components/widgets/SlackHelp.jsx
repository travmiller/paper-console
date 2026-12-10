import React, { useState } from 'react';
import Icon from '../editor/icons';
import { CopyButton, Disclosure } from '../editor/controls';
import { useForm } from '../editor/formContext';
import { adminAuthFetch } from '../../lib/adminAuthFetch';

const APP_MANIFEST = {
  display_information: {
    name: 'PC-1 Printer',
    description: 'Print Slack messages on your Paper Console',
    background_color: '#000000',
  },
  features: {
    app_home: {
      messages_tab_enabled: true,
      messages_tab_read_only_enabled: false,
    },
    bot_user: {
      display_name: 'pc1_printer',
      always_online: true,
    },
    slash_commands: [
      {
        command: '/channels',
        description: 'List PC-1 dial channels',
        should_escape: false,
      },
      {
        command: '/channel',
        description: 'Print a PC-1 channel',
        usage_hint: '[1-8]',
        should_escape: false,
      },
    ],
  },
  oauth_config: {
    scopes: {
      bot: ['chat:write', 'im:history', 'reactions:write', 'users:read', 'files:read'],
    },
  },
  settings: {
    event_subscriptions: {
      bot_events: ['message.im'],
    },
    org_deploy_enabled: false,
    socket_mode_enabled: true,
    token_rotation_enabled: false,
  },
};

const MANIFEST_JSON = JSON.stringify(APP_MANIFEST, null, 2);

const tokensFrom = (root = {}) => ({
  bot: String(root.bot_token || '').trim(),
  app: String(root.app_token || '').trim(),
});

/** The setup steps, first in the form and open until both tokens are in. */
export const SlackGuide = ({ title = 'How to connect Slack' }) => {
  const { root } = useForm();
  const { bot, app } = tokensFrom(root);
  const connected = bot.startsWith('xoxb-') && app.startsWith('xapp-');
  return (
    <Disclosure title={title} summary={connected ? 'Tokens are in. Open again any time.' : 'Four steps, about five minutes'} defaultOpen={!connected}>
      <ol className='steps'>
        <li>
          Copy the app manifest, then at{' '}
          <a href='https://api.slack.com/apps' target='_blank' rel='noreferrer'>
            api.slack.com/apps
          </a>{' '}
          choose <b>Create New App</b>, <b>From a manifest</b>, pick your workspace and paste it.
        </li>
        <li>
          Under <b>Basic Information</b>, <b>App-Level Tokens</b>: generate a token with <code>connections:write</code>. Paste it
          below as the App token.
        </li>
        <li>
          Under <b>Install App</b>, install to your workspace and paste the <b>Bot User OAuth Token</b> below as the Bot token.
        </li>
        <li>
          Send the bot a DM. Text, links and pictures print; <code>/channel 3</code> prints dial channel 3.
        </li>
      </ol>
      <div style={{ marginBottom: 14 }}>
        <CopyButton text={MANIFEST_JSON} label='Copy app manifest' className='ed-btn' />
      </div>
    </Disclosure>
  );
};

/** Test connection, with the answer under the button. */
export const SlackTest = () => {
  const { root } = useForm();
  const { bot, app } = tokensFrom(root);
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState(null);

  const run = async () => {
    setTesting(true);
    setResult(null);
    try {
      const response = await adminAuthFetch('/api/slack/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bot_token: bot, app_token: app }),
      });
      setResult(await response.json());
    } catch (error) {
      setResult({ ok: false, error: error.message });
    } finally {
      setTesting(false);
    }
  };

  return (
    <div className='f'>
      <button type='button' className='ed-btn' onClick={run} disabled={testing || !bot || !app}>
        <Icon name='plugs-connected' />
        {testing ? 'Testing…' : 'Test connection'}
      </button>
      {!bot || !app ? <p className='f-h' style={{ margin: '6px 0 0' }}>Paste both tokens to test.</p> : null}
      {result ? (
        <div className={`res${result.ok ? '' : ' bad'}`} aria-live='polite'>
          {result.ok ? (
            <>
              <small>Connected</small>
              {result.team || 'Your workspace'}
              {result.bot ? `, as @${result.bot}` : ''}
            </>
          ) : (
            <>
              <small>Couldn’t connect</small>
              {result.error}
            </>
          )}
        </div>
      ) : null}
    </div>
  );
};
