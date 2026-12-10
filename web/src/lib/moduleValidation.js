import { normalizePrintWebhookEndpointPath } from '../utils';

export const getModuleValidationErrors = (module) => {
  const errors = {};
  const config = module?.config || {};

  if (!String(module?.name || '').trim()) {
    errors.name = 'Give it a name. It prints at the top of each receipt.';
  }

  if (module?.type === 'email') {
    const email = String(config.email_user || '').trim();
    const password = String(config.email_password || '').trim();
    const provider = String(config.email_service || 'Gmail');
    const host = String(config.email_host || '').trim();
    const port = Number(config.email_port ?? 993);

    if (!email) {
      errors.email_user = 'Enter the email address to check.';
    } else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      errors.email_user = 'That doesn’t look like an email address yet.';
    }

    if (!password) {
      errors.email_password = 'Paste the app password.';
    }

    if (provider === 'Custom') {
      if (!host) {
        errors.email_host = 'Enter the IMAP server, such as imap.example.com.';
      }
      if (!Number.isFinite(port) || port < 1 || port > 65535) {
        errors.email_port = 'Use a port from 1 to 65535. It’s usually 993.';
      }
    }
  }

  if (module?.type === 'webhook') {
    const url = String(config.url || '').trim();
    const method = String(config.method || 'GET').toUpperCase();
    const body = String(config.body || '').trim();
    const authType = String(config.auth_type || 'none').toLowerCase();
    const authUsername = String(config.auth_username || '').trim();
    const authPassword = String(config.auth_password || '');

    if (!url) {
      errors.url = 'Enter the address to fetch.';
    } else {
      try {
        const parsed = new URL(url);
        if (!['http:', 'https:'].includes(parsed.protocol)) {
          errors.url = 'Start the address with http:// or https://.';
        }
      } catch {
        errors.url = 'That doesn’t look like a web address yet.';
      }
    }

    if (method === 'POST' && body) {
      try {
        JSON.parse(body);
      } catch {
        errors.body = 'The body isn’t valid JSON yet.';
      }
    }

    if (!['none', 'basic', 'digest'].includes(authType)) {
      errors.auth_type = 'Choose None, Basic or Digest.';
    }

    if (['basic', 'digest'].includes(authType)) {
      if (!authUsername) {
        errors.auth_username = 'Enter the username.';
      }
      if (!authPassword) {
        errors.auth_password = 'Enter the password.';
      }
    }
  }

  if (module?.type === 'slack') {
    const botToken = String(config.bot_token || '').trim();
    const appToken = String(config.app_token || '').trim();

    if (!botToken) {
      errors.bot_token = 'Paste the bot token. It starts with xoxb-.';
    } else if (!botToken.startsWith('xoxb-')) {
      errors.bot_token = 'Bot tokens start with xoxb-. This one doesn’t.';
    }

    if (!appToken) {
      errors.app_token = 'Paste the app token. It starts with xapp-.';
    } else if (!appToken.startsWith('xapp-')) {
      errors.app_token = 'App tokens start with xapp-. This one doesn’t.';
    }

    const allowedIds = String(config.allowed_user_ids || '').trim();
    if (allowedIds && !/^[A-Za-z0-9,\s]+$/.test(allowedIds)) {
      errors.allowed_user_ids = 'Use Slack member IDs separated by commas, like U0123ABC.';
    }
  }

  if (module?.type === 'news' && !String(config.news_api_key || '').trim()) {
    errors.news_api_key = 'Paste your NewsAPI key. It’s free from newsapi.org.';
  }

  if (module?.type === 'image' && !String(config.image_data || '').trim()) {
    errors.image_data = 'Choose a picture to print.';
  }

  if (module?.type === 'print_webhook') {
    const endpointPath = String(config.endpoint_path || '').trim();
    const enabledTypes = [config.accept_text, config.accept_images, config.accept_json].some(Boolean);

    if (endpointPath && !normalizePrintWebhookEndpointPath(endpointPath)) {
      errors.endpoint_path = 'Use only letters, numbers and hyphens.';
    }

    if (!enabledTypes) {
      errors.accept_text = 'Tick at least one kind of thing to print.';
    }
  }

  return errors;
};

export const getModuleValidationIssueCount = (module) => Object.keys(getModuleValidationErrors(module)).length;
