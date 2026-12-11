import { useState, useEffect, useRef } from 'react';
import WiFiSetup from './WiFiSetup';
import GeneralSettings from './components/GeneralSettings';
import ChannelList from './components/ChannelList';
import AddModuleModal from './components/AddModuleModal';
import EditModuleModal from './components/EditModuleModal';
import ScheduleModal from './components/ScheduleModal';
import APInstructionsModal from './components/APInstructionsModal';
import StatusMessage from './components/StatusMessage';
import ResetSettingsButton from './components/ResetSettingsButton';
import SettingsLogin from './components/SettingsLogin';
import { useModuleTypes } from './hooks/useModuleTypes';
import useTheme from './hooks/useTheme';
import GitHubIcon from './assets/GitHubIcon';
import BorderWidthIcon from './assets/BorderWidthIcon';
import PreferencesIcon from './assets/PreferencesIcon';
import {
  adminAuthFetch,
  fetchAdminAuthStatus,
  loginAdminSession,
} from './lib/adminAuthFetch';


function App() {
  const [wifiMode, setWifiMode] = useState(null); // null = checking, 'client' = normal, 'ap' = setup mode
  const [wifiStatus, setWifiStatus] = useState(null); // WiFi connection status
  const { moduleTypes } = useModuleTypes();
  const [settings, setSettings] = useState({
    timezone: '',
    latitude: 0,
    longitude: 0,
    city_name: '',
    time_format: '12h',
    release_channel: 'stable',
    modules: {},
    channels: {},
  });
  const [modules, setModules] = useState({});
  // Undefined until settings load; the index.html pre-paint script holds
  // the last known theme in the meantime.
  useTheme(settings.theme);
  const [status, setStatus] = useState({ type: '', message: '' });
  const [loading, setLoading] = useState(true);
  // The page holds placeholder settings until the real ones arrive. Nothing may be
  // edited or saved before then, or the placeholders would overwrite config.json.
  const [settingsLoaded, setSettingsLoaded] = useState(false);
  const [searchTerm, setSearchTerm] = useState('');
  const [searchResults, setSearchResults] = useState([]);
  const [isSearching, setIsSearching] = useState(false);
  const [activeTab, setActiveTab] = useState('channels'); // 'general', 'channels'
  const [showAddModuleModal, setShowAddModuleModal] = useState(null); // channel position or null
  const [showCreateUnassignedModal, setShowCreateUnassignedModal] = useState(false); // true/false for unassigned module creation
  const [showEditModuleModal, setShowEditModuleModal] = useState(null); // module ID or null
  const [lastCreatedModuleId, setLastCreatedModuleId] = useState(null); // opens guides on a module's first edit
  const [editingModule, setEditingModule] = useState(null); // Local copy of module being edited
  const [showScheduleModal, setShowScheduleModal] = useState(null); // channel position or null
  const [showModuleScheduleModal, setShowModuleScheduleModal] = useState(null); // module id or null
  const [showAPInstructions, setShowAPInstructions] = useState(false);
  const [authInfo, setAuthInfo] = useState(null);
  const [authError, setAuthError] = useState('');
  const [isAuthenticating, setIsAuthenticating] = useState(false);

  // Debounce timers for module updates
  // Debounce timer for location search (respects Nominatim 1 req/sec limit)
  const locationSearchTimer = useRef(null);

  // Responses that carry the whole settings can arrive out of order. Each change or
  // reload starts a new generation; a whole-settings response is shown only if nothing
  // newer has started since, so an older copy never replaces a newer one on screen.
  const snapshotGeneration = useRef(0);
  const nextGeneration = () => {
    snapshotGeneration.current += 1;
    return snapshotGeneration.current;
  };
  const isCurrent = (generation) => generation === snapshotGeneration.current;

  // Every request that changes settings, modules or channels goes through here. If one
  // fails, reload what PC-1 saved, so the page never keeps an edit that didn't happen.
  const changeFetch = async (url, options) => {
    nextGeneration();
    try {
      const response = await adminAuthFetch(url, options);
      if (!response.ok) reloadSaved();
      return response;
    } catch (err) {
      reloadSaved();
      throw err;
    }
  };

  // Show the settings PC-1 has saved. Starts a new generation, so any older response
  // still on its way is ignored.
  const reloadSaved = async () => {
    try {
      await loadProtectedData();
    } catch (err) {
      console.error('Error reloading settings:', err);
      setSettingsLoaded(false);
    }
  };

  const loadProtectedData = async () => {
    const generation = nextGeneration();
    const [settingsData, modulesData] = await Promise.all([
      adminAuthFetch('/api/settings').then(async (res) => {
        if (!res.ok) throw new Error('Failed to load settings');
        return res.json();
      }),
      adminAuthFetch('/api/modules').then(async (res) => {
        if (!res.ok) throw new Error('Failed to load modules');
        return res.json();
      }),
    ]);
    if (!isCurrent(generation)) return; // a newer change or reload has started
    setSettings(settingsData);
    setModules(modulesData.modules || {});
    setSettingsLoaded(true);
  };

  // Check WiFi status on mount
  // Module editors link to General settings (e.g. Astronomy's location).
  useEffect(() => {
    // The editor saves and closes itself; this just switches tabs.
    const openGeneral = () => {
      setActiveTab('general');
      window.scrollTo({ top: 0 });
    };
    window.addEventListener('pc1:open-general-settings', openGeneral);
    return () => window.removeEventListener('pc1:open-general-settings', openGeneral);
  }, []);

  useEffect(() => {
    let isFirstLoad = true;

    const fetchWifiStatus = async () => {
      try {
        const response = await fetch('/api/wifi/status');
        const data = await response.json();
        setWifiStatus(data);
        setWifiMode(data.mode);

        // If in AP mode, don't fetch settings yet
        if (data.mode === 'ap') {
          if (isFirstLoad) setLoading(false);
          return;
        }

        // On first load, fetch settings
        if (isFirstLoad) {
          try {
            const auth = await fetchAdminAuthStatus();
            setAuthInfo(auth);

            if (auth?.login_required && !auth?.authenticated) {
              setLoading(false);
              isFirstLoad = false;
              return;
            }

            await loadProtectedData();
            setAuthError('');
            setLoading(false);
          } catch (err) {
            console.error('Error fetching data:', err);
            setStatus({ type: 'error', message: 'Failed to load settings. Is the backend running?' });
            setLoading(false);
          }
          isFirstLoad = false;
        }
      } catch (err) {
        console.error('Error fetching WiFi status:', err);
        if (isFirstLoad) setLoading(false);
      }
    };

    fetchWifiStatus();

    const handleAuthRequired = (event) => {
      // Lock the editor until a fresh load after signing in again, and drop any
      // response still on its way from before.
      nextGeneration();
      setSettingsLoaded(false);
      setAuthInfo((prev) => ({ ...(prev || {}), authenticated: false, login_required: true }));
      setAuthError(event?.detail?.message || 'Your session expired. Enter the Device Password again.');
    };
    window.addEventListener('pc1-auth-required', handleAuthRequired);

    // Update WiFi status every 10 seconds
    const interval = setInterval(fetchWifiStatus, 10000);
    return () => {
      clearInterval(interval);
      window.removeEventListener('pc1-auth-required', handleAuthRequired);
      // Cleanup location search timer
      if (locationSearchTimer.current) {
        clearTimeout(locationSearchTimer.current);
      }
    };
    // Runs once on mount; loadProtectedData only uses setters and a ref.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleLogin = async (password, remember) => {
    setIsAuthenticating(true);
    setAuthError('');
    try {
      const auth = await loginAdminSession(password, remember);
      setLoading(true); // "Loading settings…" rather than a stale editor or the retry screen
      setAuthInfo({ ...(auth || {}), authenticated: true, login_required: true });
      await loadProtectedData();
      setLoading(false);
    } catch (err) {
      setLoading(false);
      console.error('Error authenticating:', err);
      setAuthError(err.message || 'Failed to unlock settings');
    } finally {
      setIsAuthenticating(false);
    }
  };

  const handleSearch = async (term) => {
    setSearchTerm(term);
    if (term.length < 2) {
      setSearchResults([]);
      setIsSearching(false);
      if (locationSearchTimer.current) {
        clearTimeout(locationSearchTimer.current);
        locationSearchTimer.current = null;
      }
      return;
    }

    // Clear previous timer
    if (locationSearchTimer.current) {
      clearTimeout(locationSearchTimer.current);
    }

    // Debounce search to respect Nominatim API rate limit (1 req/sec)
    // Wait 500ms after user stops typing before searching
    setIsSearching(true);
    locationSearchTimer.current = setTimeout(async () => {
      try {
        console.log('Searching for:', term);
        // Always use local database (no API)
        // Add timeout to prevent hanging (15 seconds max)
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 15000);

        const response = await fetch(`/api/location/search?q=${encodeURIComponent(term)}&limit=20&use_api=false`, {
          signal: controller.signal,
        });
        clearTimeout(timeoutId);

        if (!response.ok) {
          throw new Error(`HTTP error! status: ${response.status}`);
        }

        const data = await response.json();
        console.log('Search results:', data.results?.length || 0);

        if (data.results) {
          setSearchResults(data.results);
        } else {
          setSearchResults([]);
        }
      } catch (err) {
        if (err.name === 'AbortError') {
          console.warn('Location search timed out');
          // Don't clear results on timeout, just stop spinning
        } else {
          console.error('Error fetching locations:', err);
          setSearchResults([]);
        }
      } finally {
        setIsSearching(false);
        locationSearchTimer.current = null;
      }
    }, 500); // 500ms debounce
  };

  const updateChannelSchedule = async (position, schedule) => {
    try {
      const response = await changeFetch(`/api/channels/${position}/schedule`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(schedule),
      });

      if (!response.ok) throw new Error('Failed to update schedule');

      const data = await response.json();
      setSettings((prev) => ({
        ...prev,
        channels: { ...prev.channels, [position]: data.channel },
      }));
      setStatus({ type: 'success', message: 'Schedule updated!' });
      setTimeout(() => setStatus({ type: '', message: '' }), 3000);
    } catch (err) {
      console.error('Error updating schedule:', err);
      setStatus({ type: 'error', message: 'Failed to update schedule' });
    }
  };

  const updateModuleSchedule = async (moduleId, schedule) => {
    try {
      const response = await changeFetch(`/api/modules/${moduleId}/schedule`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(schedule),
      });

      if (!response.ok) throw new Error('Failed to update schedule');

      const data = await response.json();
      setModules((prev) => ({ ...prev, [moduleId]: data.module }));
      setStatus({ type: 'success', message: 'Schedule updated!' });
      setTimeout(() => setStatus({ type: '', message: '' }), 3000);
    } catch (err) {
      console.error('Error updating module schedule:', err);
      setStatus({ type: 'error', message: 'Failed to update schedule' });
    }
  };

  const triggerChannelPrint = async (position) => {
    try {
      const response = await adminAuthFetch(`/action/print-channel/${position}`, { method: 'POST' });

      if (!response.ok) throw new Error('Failed to trigger print');

      setStatus({ type: 'success', message: `Printing Channel ${position}...` });
      setTimeout(() => setStatus({ type: '', message: '' }), 3000);
    } catch (err) {
      console.error('Error triggering print:', err);
      setStatus({ type: 'error', message: 'Failed to trigger print' });
    }
  };

  const triggerModulePrint = async (moduleId) => {
    try {
      const response = await adminAuthFetch(`/debug/print-module/${moduleId}`, { method: 'POST' });

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({ detail: 'Failed to trigger print' }));
        throw new Error(errorData.detail || 'Failed to trigger print');
      }

      const data = await response.json();
      setStatus({ type: 'success', message: data.message || 'Printing module...' });
      setTimeout(() => setStatus({ type: '', message: '' }), 3000);
    } catch (err) {
      console.error('Error triggering module print:', err);
      setStatus({ type: 'error', message: err.message || 'Failed to trigger print' });
      setTimeout(() => setStatus({ type: '', message: '' }), 3000);
    }
  };


  // --- Settings Save ---

  const saveGlobalSettings = async (updates) => {
    if (!settingsLoaded) return; // never save the placeholders
    // Optimistic update
    setSettings((prev) => ({ ...prev, ...updates }));

    // Send only the changed fields. Sending the whole page's copy would write back
    // modules and channels as this page last saw them, undoing newer changes.
    await applyServerSettings(
      changeFetch('/api/settings', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(updates),
      }),
    );
  };

  // Take the server's answer to a settings change as the truth. If the change failed,
  // reload so the page doesn't keep showing an optimistic edit that never saved.
  const applyServerSettings = async (request) => {
    const generation = snapshotGeneration.current; // the change itself just started one
    try {
      const response = await request;
      if (!response.ok) throw new Error('Failed to save settings');
      const data = await response.json();
      if (data?.config && isCurrent(generation)) {
        setSettings(data.config);
        setModules(data.config.modules || {});
      }
    } catch (err) {
      // changeFetch has already reloaded the saved settings.
      console.error('Error saving settings:', err);
      setStatus({ type: 'error', message: 'Couldn’t save that change. Showing the saved settings.' });
    }
  };

  // After an import or reset, show what PC-1 saved rather than the response, so an
  // older response still on its way can't replace it.
  const applyImportedConfig = async (config, message = 'Configuration imported successfully!') => {
    if (!config) {
      return;
    }
    await reloadSaved();
    setStatus({ type: 'success', message });
    setTimeout(() => setStatus({ type: '', message: '' }), 4000);
  };

  const selectLocation = (location) => {
    // Use city field if available (just city name), otherwise use name (which may include state)
    // This prevents double state abbreviations in display
    const cityName = location.city || location.name;

    const updates = {
      city_name: cityName,
      state: location.state,
      latitude: location.latitude,
      longitude: location.longitude,
      timezone: location.timezone,
    };

    setSearchTerm('');
    setSearchResults([]);
    saveGlobalSettings(updates);
  };

  // --- Module Management ---

  const getDefaultConfig = (moduleType) => {
    const defaults = {
      news: { news_api_key: '' },
      rss: { sources: ['good_news'], rss_feeds: [], num_articles: 2, show_qr: true },
      email: { email_host: 'imap.gmail.com', email_user: '', email_password: '', polling_interval: 60 },
      calendar: { ical_sources: [], view_mode: 'month' },
      webhook: {
        url: '',
        method: 'GET',
        headers: {},
        json_path: '',
        auth_type: 'none',
        auth_username: '',
        auth_password: '',
      },
      print_webhook: {
        token: '',
        endpoint_path: '',
        print_sender_ip: false,
        print_content_type: false,
        print_user_agent: false,
        accept_text: true,
        accept_images: true,
        accept_json: true,
        max_image_height_dots: 4096,
      },
      text: { content_doc: { type: 'doc', content: [{ type: 'paragraph' }] } },
      slack: {
        bot_token: '',
        app_token: '',
        auto_print_messages: true,
        allowed_user_ids: '',
      },
    };
    // Start from every default the module's settings declare, so a new module
    // saves the same values its settings screen shows.
    const schema = moduleTypes.find((m) => m.id === moduleType)?.configSchema;
    const fromSchema = {};
    Object.entries(schema?.properties || {}).forEach(([key, prop]) => {
      if (prop && prop.default !== undefined) {
        fromSchema[key] = JSON.parse(JSON.stringify(prop.default));
      }
    });
    return { ...fromSchema, ...(defaults[moduleType] || {}) };
  };

  const createModule = async (moduleType, name = '') => {
    try {
      const response = await changeFetch('/api/modules', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          type: moduleType,
          name: name || `${moduleTypes.find((m) => m.id === moduleType)?.label || moduleType}`,
          config: getDefaultConfig(moduleType),
        }),
      });

      if (!response.ok) {
        let detail = 'Failed to create module';
        try {
          const errorData = await response.json();
          if (typeof errorData?.detail === 'string' && errorData.detail.trim()) {
            detail = errorData.detail.trim();
          }
        } catch {
          // Fall back to the generic message if the error body is not JSON.
        }
        throw new Error(detail);
      }

      const data = await response.json();
      setModules((prev) => ({ ...prev, [data.module.id]: data.module }));
      setLastCreatedModuleId(data.module.id);
      setStatus({ type: 'success', message: 'Module created successfully!' });
      setTimeout(() => setStatus({ type: '', message: '' }), 3000);
      return data.module;
    } catch (err) {
      console.error('Error creating module:', err);
      setStatus({ type: 'error', message: err.message || 'Failed to create module' });
      return null;
    }
  };

  const updateModule = async (moduleId, updates) => {
    try {
      const targetModule = modules[moduleId];
      if (!targetModule) {
        console.error(`[UPDATE] Module ${moduleId} not found`);
        throw new Error('Module not found');
      }

      if (updates.type && updates.type !== targetModule.type) {
        console.error(
          `[UPDATE] Type mismatch! Target module is ${targetModule.type}, but update has type ${updates.type}. Rejecting update.`,
        );
        throw new Error('Module type mismatch');
      }

      if (updates.id && updates.id !== moduleId) {
        console.error(`[UPDATE] ID mismatch! Target module ID is ${moduleId}, but update has ID ${updates.id}. Rejecting update.`);
        throw new Error('Module ID mismatch');
      }

      if (updates.config) {
        const cleanedConfig = { ...updates.config };
        if (targetModule.type === 'news') {
          if (cleanedConfig.rss_feeds) delete cleanedConfig.rss_feeds;
          delete cleanedConfig.enable_newsapi;
        } else if (targetModule.type === 'rss') {
          if (cleanedConfig.news_api_key) delete cleanedConfig.news_api_key;
          delete cleanedConfig.enable_newsapi;
        }
        updates.config = cleanedConfig;
      }

      setModules((prev) => {
        const module = prev[moduleId];
        if (!module) return prev;
        return { ...prev, [moduleId]: { ...module, ...updates } };
      });

      const moduleToUpdate = { ...targetModule, ...updates };
      moduleToUpdate.id = moduleId;

      const response = await changeFetch(`/api/modules/${moduleId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(moduleToUpdate),
      });

      if (!response.ok) {
        let detail = 'Failed to update module';
        try {
          const errorData = await response.json();
          if (typeof errorData?.detail === 'string' && errorData.detail.trim()) {
            detail = errorData.detail.trim();
          }
        } catch {
          // Fall back to the generic message if the error body is not JSON.
        }
        throw new Error(detail);
      }

      const data = await response.json();
      setModules((prev) => ({ ...prev, [moduleId]: data.module }));
      setStatus({ type: 'success', message: 'Module updated successfully!' });
      setTimeout(() => setStatus({ type: '', message: '' }), 3000);
      return data.module;
    } catch (err) {
      console.error('Error updating module:', err);
      setStatus({ type: 'error', message: err.message || 'Failed to update module' });
      const response = await adminAuthFetch(`/api/modules/${moduleId}`);
      if (response.ok) {
        const data = await response.json();
        setModules((prev) => ({ ...prev, [moduleId]: data.module }));
      }
      throw err;
    }
  };

  const deleteModule = async (moduleId) => {
    if (!confirm('Are you sure you want to delete this module?')) {
      return;
    }

    try {
      const assignments = [];
      for (const [pos, channel] of Object.entries(settings.channels)) {
        if (channel.modules && channel.modules.some((m) => m.module_id === moduleId)) {
          assignments.push(pos);
        }
      }

      for (const pos of assignments) {
        await changeFetch(`/api/channels/${pos}/modules/${moduleId}`, {
          method: 'DELETE',
        });
      }

      const response = await changeFetch(`/api/modules/${moduleId}`, {
        method: 'DELETE',
      });

      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.detail || 'Failed to delete module');
      }

      setModules((prev) => {
        const newModules = { ...prev };
        delete newModules[moduleId];
        return newModules;
      });

      setSettings((prev) => {
        const updatedChannels = { ...prev.channels };
        for (const pos in updatedChannels) {
          if (updatedChannels[pos].modules) {
            updatedChannels[pos].modules = updatedChannels[pos].modules.filter((m) => m.module_id !== moduleId);
          }
        }
        return { ...prev, channels: updatedChannels };
      });

      setStatus({ type: 'success', message: 'Module deleted successfully!' });
      setTimeout(() => setStatus({ type: '', message: '' }), 3000);

      if (showEditModuleModal === moduleId) {
        setShowEditModuleModal(null);
        setEditingModule(null);
      }
    } catch (err) {
      console.error('Error deleting module:', err);
      setStatus({ type: 'error', message: err.message || 'Failed to delete module' });
    }
  };

  // --- Channel Management ---

  const assignModuleToChannel = async (position, moduleId, order = null, options = {}) => {
    try {
      if (options?.optimistic) {
        setSettings((prev) => {
          const channels = { ...(prev.channels || {}) };
          const channel = channels[position] ? { ...channels[position] } : { modules: [] };
          const existing = (channel.modules || [])
            .filter((assignment) => assignment.module_id !== moduleId)
            .sort((a, b) => a.order - b.order);
          const insertIndex = order === null ? existing.length : Math.max(0, Math.min(order, existing.length));
          const next = [...existing];
          next.splice(insertIndex, 0, { module_id: moduleId, order: insertIndex });
          channel.modules = next.map((assignment, idx) => ({ ...assignment, order: idx }));
          channels[position] = channel;
          return { ...prev, channels };
        });
      }

      const response = await changeFetch(`/api/channels/${position}/modules?module_id=${moduleId}${order !== null ? `&order=${order}` : ''}`, {
        method: 'POST',
      });

      if (!response.ok) throw new Error('Failed to assign module');

      const data = await response.json();
      setSettings((prev) => ({
        ...prev,
        channels: { ...prev.channels, [position]: data.channel },
      }));
      if (!options?.silent) {
        setStatus({ type: 'success', message: 'Module assigned to channel!' });
        setTimeout(() => setStatus({ type: '', message: '' }), 3000);
      }
      return data.channel;
    } catch (err) {
      console.error('Error assigning module:', err);
      setStatus({ type: 'error', message: err.message || 'Failed to assign module' });
      return null;
    }
  };

  const removeModuleFromChannel = async (position, moduleId, options = {}) => {
    try {
      if (options?.optimistic) {
        setSettings((prev) => {
          const existingChannel = prev.channels?.[position];
          if (!existingChannel || !existingChannel.modules) return prev;
          const remaining = existingChannel.modules
            .filter((assignment) => assignment.module_id !== moduleId)
            .sort((a, b) => a.order - b.order)
            .map((assignment, idx) => ({ ...assignment, order: idx }));
          return {
            ...prev,
            channels: {
              ...prev.channels,
              [position]: { ...existingChannel, modules: remaining },
            },
          };
        });
      }

      const response = await changeFetch(`/api/channels/${position}/modules/${moduleId}`, {
        method: 'DELETE',
      });

      if (!response.ok) throw new Error('Failed to remove module');

      const data = await response.json();
      setSettings((prev) => ({
        ...prev,
        channels: { ...prev.channels, [position]: data.channel },
      }));
      if (!options?.silent) {
        setStatus({ type: 'success', message: 'Module removed from channel!' });
        setTimeout(() => setStatus({ type: '', message: '' }), 3000);
      }
      return data.channel;
    } catch (err) {
      console.error('Error removing module:', err);
      setStatus({ type: 'error', message: err.message || 'Failed to remove module' });
      return null;
    }
  };

  const reorderChannelModules = async (position, moduleOrders, options = {}) => {
    try {
      if (options?.optimistic) {
        setSettings((prev) => {
          const existingChannel = prev.channels?.[position];
          if (!existingChannel || !existingChannel.modules) return prev;
          const existingIds = existingChannel.modules.map((assignment) => assignment.module_id);
          const existingSet = new Set(existingIds);
          const orders = moduleOrders || {};
          const orderedIds = Object.entries(orders)
            .sort((a, b) => a[1] - b[1])
            .map(([id]) => id)
            .filter((id) => existingSet.has(id));
          const remaining = existingIds.filter((id) => !Object.prototype.hasOwnProperty.call(orders, id));
          const finalIds = [...orderedIds, ...remaining];
          const nextModules = finalIds.map((id, idx) => ({ module_id: id, order: idx }));
          return {
            ...prev,
            channels: {
              ...prev.channels,
              [position]: { ...existingChannel, modules: nextModules },
            },
          };
        });
      }

      const response = await changeFetch(`/api/channels/${position}/modules/reorder`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(moduleOrders),
      });

      if (!response.ok) throw new Error('Failed to reorder modules');

      const data = await response.json();
      setSettings((prev) => ({
        ...prev,
        channels: { ...prev.channels, [position]: data.channel },
      }));
      return data.channel;
    } catch (err) {
      console.error('Error reordering modules:', err);
      setStatus({ type: 'error', message: 'Failed to reorder modules' });
      return null;
    }
  };

  const moveModuleInChannel = (position, moduleId, direction) => {
    const channel = settings.channels[position];
    if (!channel || !channel.modules) return;

    const sortedModules = [...channel.modules].sort((a, b) => a.order - b.order);
    const index = sortedModules.findIndex((m) => m.module_id === moduleId);
    if (index === -1) return;

    const newIndex = direction === 'up' ? index - 1 : index + 1;
    if (newIndex < 0 || newIndex >= sortedModules.length) return;

    const tempOrder = sortedModules[index].order;
    sortedModules[index].order = sortedModules[newIndex].order;
    sortedModules[newIndex].order = tempOrder;

    const moduleOrders = {};
    sortedModules.forEach((m) => {
      moduleOrders[m.module_id] = m.order;
    });

    reorderChannelModules(position, moduleOrders, { optimistic: true });
  };

  const swapChannels = async (pos1, pos2) => {
    if (!settingsLoaded) return;
    // Optimistic swap; PC-1 swaps its own current channels, not this page's copy.
    setSettings((prev) => ({
      ...prev,
      channels: {
        ...prev.channels,
        [pos1]: prev.channels[pos2] || { modules: [] },
        [pos2]: prev.channels[pos1] || { modules: [] },
      },
    }));
    await applyServerSettings(
      changeFetch('/api/channels/swap', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ first: Number(pos1), second: Number(pos2) }),
      }),
    );
  };

  const triggerAPMode = async () => {
    try {
      const response = await adminAuthFetch('/api/wifi/ap-mode', { method: 'POST' });
      if (!response.ok) throw new Error('Failed to activate AP mode');
      setStatus({ type: 'success', message: 'AP mode activating...' });
      setShowAPInstructions(true);
    } catch {
      setStatus({ type: 'error', message: 'Failed to activate AP mode' });
    }
  };

  const handleTabKeyDown = (event, currentTab) => {
    const orderedTabs = ['general', 'channels'];
    const currentIndex = orderedTabs.indexOf(currentTab);
    if (currentIndex === -1) return;

    if (event.key === 'ArrowRight') {
      event.preventDefault();
      setActiveTab(orderedTabs[(currentIndex + 1) % orderedTabs.length]);
    } else if (event.key === 'ArrowLeft') {
      event.preventDefault();
      setActiveTab(orderedTabs[(currentIndex - 1 + orderedTabs.length) % orderedTabs.length]);
    } else if (event.key === 'Home') {
      event.preventDefault();
      setActiveTab(orderedTabs[0]);
    } else if (event.key === 'End') {
      event.preventDefault();
      setActiveTab(orderedTabs[orderedTabs.length - 1]);
    }
  };

  if (loading) {
    return <div className='max-w-[800px] w-full p-8 text-center'>Loading settings...</div>;
  }

  if (wifiMode === 'ap') {
    return <WiFiSetup wifiStatus={wifiStatus} />;
  }

  if (authInfo?.login_required && !authInfo?.authenticated) {
    return (
      <SettingsLogin
        authInfo={authInfo}
        onLogin={handleLogin}
        isSubmitting={isAuthenticating}
        error={authError}
      />
    );
  }

  if (!settingsLoaded) {
    // PC-1 may still be starting up (after an update or a restart).
    return (
      <div className='max-w-[480px] w-full mx-auto p-8 text-center'>
        <h1 className='text-xl font-bold mb-2'>Couldn't load settings</h1>
        <p className='text-sm text-gray-600 mb-6'>
          PC-1 may still be starting up. Your settings are safe. Try again in a moment.
        </p>
        <button
          type='button'
          className='px-4 py-2 border-2 border-black rounded-lg font-bold text-sm'
          onClick={() => window.location.reload()}>
          Try again
        </button>
      </div>
    );
  }

  return (
    <div
      className='max-w-[480px] w-full mx-auto px-2 pt-4 pb-12 sm:px-6 sm:pt-8 sm:pb-16 min-h-screen'
      style={{ backgroundColor: 'var(--color-bg-base)', color: 'var(--color-text-main)' }}>
      <div className='mb-8 pt-4 pb-2'>
        <h1 className='text-3xl sm:text-4xl leading-none font-bold tracking-tighter' style={{ color: 'var(--color-text-main)' }}>
          PC-1 SETTINGS
        </h1>
      </div>

      {/* Tabs */}
      <div className='flex gap-2 mb-8 border-b-2 border-dashed' style={{ borderColor: 'var(--color-border-main)' }} role='tablist' aria-label='Settings sections'>
        <button
          id='settings-tab-general'
          role='tab'
          aria-selected={activeTab === 'general'}
          aria-controls='settings-panel-general'
          tabIndex={activeTab === 'general' ? 0 : -1}
          type='button'
          onClick={() => setActiveTab('general')}
          onKeyDown={(e) => handleTabKeyDown(e, 'general')}
          className={`px-6 py-2 font-bold tracking-wider transition-all text-sm flex items-center gap-2 ${
            activeTab === 'general' ? 'border-b-2 translate-y-[2px]' : 'border-b-2 border-transparent'
          }`}
          style={
            activeTab === 'general'
              ? { borderColor: 'var(--color-border-main)', color: 'var(--color-text-main)' }
              : { color: 'var(--color-text-muted)' }
          }
          onMouseEnter={(e) => {
            if (activeTab !== 'general') e.currentTarget.style.color = 'var(--color-text-main)';
          }}
          onMouseLeave={(e) => {
            if (activeTab !== 'general') e.currentTarget.style.color = 'var(--color-text-muted)';
          }}>
          <PreferencesIcon className='w-4 h-4' aria-hidden='true' />
          GENERAL
        </button>
        <button
          id='settings-tab-channels'
          role='tab'
          aria-selected={activeTab === 'channels'}
          aria-controls='settings-panel-channels'
          tabIndex={activeTab === 'channels' ? 0 : -1}
          type='button'
          onClick={() => setActiveTab('channels')}
          onKeyDown={(e) => handleTabKeyDown(e, 'channels')}
          className={`px-6 py-2 font-bold tracking-wider transition-all text-sm flex items-center gap-2 ${
            activeTab === 'channels' ? 'border-b-2 translate-y-[2px]' : 'border-b-2 border-transparent'
          }`}
          style={
            activeTab === 'channels'
              ? { borderColor: 'var(--color-border-main)', color: 'var(--color-text-main)' }
              : { color: 'var(--color-text-muted)' }
          }
          onMouseEnter={(e) => {
            if (activeTab !== 'channels') e.currentTarget.style.color = 'var(--color-text-main)';
          }}
          onMouseLeave={(e) => {
            if (activeTab !== 'channels') e.currentTarget.style.color = 'var(--color-text-muted)';
          }}>
          <BorderWidthIcon className='w-4 h-4' aria-hidden='true' />
          CHANNELS
        </button>
      </div>

      <div className='contents'>
        <div
          id='settings-panel-general'
          role='tabpanel'
          aria-labelledby='settings-tab-general'
          hidden={activeTab !== 'general'}
          className={activeTab === 'general' ? 'contents' : 'hidden'}>
          {activeTab === 'general' && (
            <>
            <GeneralSettings
              searchTerm={searchTerm}
              searchResults={searchResults}
              isSearching={isSearching}
              handleSearch={handleSearch}
              selectLocation={selectLocation}
              settings={settings}
              saveGlobalSettings={saveGlobalSettings}
              triggerAPMode={triggerAPMode}
              wifiStatus={wifiStatus}
              onConfigImported={applyImportedConfig}
              changeFetch={changeFetch}
            />
            <div className='mt-8 flex items-center justify-between'>
              {/* GitHub Link */}
              <a
                href='https://github.com/travmiller/paper-console'
                target='_blank'
                rel='noopener noreferrer'
                className='inline-flex items-center gap-2 text-gray-600 hover:text-black transition-colors'>
                <GitHubIcon className='w-5 h-5' />
                <span className='text-sm font-mono'>paper-console</span>
              </a>

              {/* Reset Button */}
              <ResetSettingsButton changeFetch={changeFetch} onReset={reloadSaved} setStatus={setStatus} />
            </div>
            </>
          )}
        </div>

        <div
          id='settings-panel-channels'
          role='tabpanel'
          aria-labelledby='settings-tab-channels'
          hidden={activeTab !== 'channels'}
          className={activeTab === 'channels' ? 'contents' : 'hidden'}>
          {activeTab === 'channels' && (
            <ChannelList
              settings={settings}
              modules={modules}
              triggerChannelPrint={triggerChannelPrint}
              triggerModulePrint={triggerModulePrint}
              setShowScheduleModal={setShowScheduleModal}
              setShowModuleScheduleModal={setShowModuleScheduleModal}
              swapChannels={swapChannels}
              setShowEditModuleModal={setShowEditModuleModal}
              setEditingModule={setEditingModule}
              moveModuleInChannel={moveModuleInChannel}
              assignModuleToChannel={assignModuleToChannel}
              reorderChannelModules={reorderChannelModules}
              removeModuleFromChannel={removeModuleFromChannel}
              setShowAddModuleModal={setShowAddModuleModal}
              setShowCreateUnassignedModal={setShowCreateUnassignedModal}
              wifiStatus={wifiStatus}
            />
          )}
        </div>


        <AddModuleModal
          channelPosition={showAddModuleModal}
          onClose={() => setShowAddModuleModal(null)}
          onCreateModule={createModule}
          onAssignModule={assignModuleToChannel}
          onOpenEdit={(moduleId, module) => {
            setShowEditModuleModal(moduleId);
            setEditingModule(module);
          }}
        />

        {/* Modal for creating unassigned modules */}
        {showCreateUnassignedModal && (
          <AddModuleModal
            channelPosition={null}
            isUnassigned={true}
            onClose={() => setShowCreateUnassignedModal(false)}
            onCreateModule={async (moduleType) => {
              const newModule = await createModule(moduleType);
              if (newModule) {
                setShowCreateUnassignedModal(false);
                setShowEditModuleModal(newModule.id);
                setEditingModule(JSON.parse(JSON.stringify(newModule)));
              }
              return newModule;
            }}
            onAssignModule={async () => {
              // No-op for unassigned modules
            }}
            onOpenEdit={(moduleId, module) => {
              setShowEditModuleModal(moduleId);
              setEditingModule(module);
            }}
          />
        )}

        <EditModuleModal
          moduleId={showEditModuleModal}
          module={editingModule}
          setModule={setEditingModule}
          onClose={() => {
            setShowEditModuleModal(null);
            setEditingModule(null);
            setLastCreatedModuleId(null);
          }}
          onSave={updateModule}
          onDelete={deleteModule}
          isNew={showEditModuleModal !== null && showEditModuleModal === lastCreatedModuleId}
        />

        <ScheduleModal
          open={showScheduleModal !== null}
          title={`Schedule Channel ${showScheduleModal}`}
          noun='channel'
          owner={settings.channels[showScheduleModal] || {}}
          onClose={() => setShowScheduleModal(null)}
          onUpdate={(newSchedule) => updateChannelSchedule(showScheduleModal, newSchedule)}
          timeFormat={settings.time_format}
          timezone={settings.timezone}
        />

        <ScheduleModal
          open={showModuleScheduleModal !== null && Boolean(modules[showModuleScheduleModal])}
          title={`Schedule ${modules[showModuleScheduleModal]?.name?.trim() || 'Module'}`}
          noun='module'
          owner={modules[showModuleScheduleModal] || {}}
          onClose={() => setShowModuleScheduleModal(null)}
          onUpdate={(newSchedule) => updateModuleSchedule(showModuleScheduleModal, newSchedule)}
          timeFormat={settings.time_format}
          timezone={settings.timezone}
        />

        <APInstructionsModal show={showAPInstructions} wifiStatus={wifiStatus} />

        <StatusMessage status={status} />
      </div>
    </div>
  );
}

export default App;
