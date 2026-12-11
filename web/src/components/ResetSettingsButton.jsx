import React from 'react';

const ResetSettingsButton = ({ changeFetch, onReset, setStatus }) => {
  const handleReset = async () => {
    if (confirm('Are you sure you want to reset ALL settings to default? This cannot be undone.')) {
      try {
        const res = await changeFetch('/api/settings/reset', { method: 'POST' });
        if (!res.ok) throw new Error('Failed to reset settings');
        await onReset(); // show the defaults PC-1 saved, modules included
        setStatus({ type: 'success', message: 'Settings reset to defaults.' });
      } catch (err) {
        console.error(err);
        setStatus({ type: 'error', message: 'Failed to reset settings.' });
      }
    }
  };

  return (
    <button
      onClick={handleReset}
      className='text-xs text-red-400 hover:text-red-300 border border-red-800/40 hover:border-red-700/60 rounded px-3 py-1.5 bg-transparent transition-colors cursor-pointer'>
      Reset All Settings to Default
    </button>
  );
};

export default ResetSettingsButton;
