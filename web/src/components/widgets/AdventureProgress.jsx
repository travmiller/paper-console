import React, { useCallback, useEffect, useState } from 'react';
import { commonClasses } from '../../design-tokens';
import { adminAuthFetch } from '../../lib/adminAuthFetch';

/**
 * Lists each story on an Adventure module with its progress and a Restart button.
 * Restarting sends one story back to its first scene; endings found are kept.
 */
const AdventureProgress = ({ moduleId }) => {
    const [stories, setStories] = useState(null);
    const [error, setError] = useState(null);
    const [busy, setBusy] = useState(null); // story id being restarted
    const [restarted, setRestarted] = useState(null); // story id just restarted

    const load = useCallback(async () => {
        if (!moduleId) return;
        try {
            const response = await adminAuthFetch(`/api/modules/${moduleId}/adventure-progress`);
            if (!response.ok) throw new Error();
            const data = await response.json();
            setStories(data.stories || []);
            setError(null);
        } catch {
            setError('Could not load story progress.');
        }
    }, [moduleId]);

    useEffect(() => {
        load();
    }, [load]);

    const restart = async (story) => {
        const ok = window.confirm(
            `Restart ${story.title}? You'll lose your place in the story. Endings you've found are kept.`
        );
        if (!ok) return;
        setBusy(story.id);
        try {
            const response = await adminAuthFetch(`/api/modules/${moduleId}/actions/restart`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ story: story.id }),
            });
            if (!response.ok) throw new Error();
            setRestarted(story.id);
            setTimeout(() => setRestarted(null), 2000);
            await load();
        } catch {
            setError(`Could not restart ${story.title}.`);
        } finally {
            setBusy(null);
        }
    };

    if (!moduleId) {
        return <p className={commonClasses.textSubtle}>Save this module to see story progress.</p>;
    }
    if (error && !stories) {
        return <p className="text-xs text-red-600">{error}</p>;
    }
    if (!stories) {
        return <p className={commonClasses.textSubtle}>Loading…</p>;
    }

    return (
        <div>
            <ul className={`${commonClasses.cardNested} py-0`}>
                {stories.map((story, index) => (
                    <li
                        key={story.id}
                        className={`flex items-center justify-between gap-3 py-2.5 ${index > 0 ? 'border-t-2 border-gray-300' : ''}`}
                    >
                        <div className="min-w-0">
                            <div className="text-sm font-bold text-black truncate">{story.title}</div>
                            <div className="text-xs text-gray-500">
                                {story.status_label} · {story.endings_found} of {story.endings_total} endings found
                            </div>
                        </div>
                        {restarted === story.id ? (
                            <span className="text-xs text-green-600 shrink-0">✓ Restarted</span>
                        ) : (
                            <button
                                type="button"
                                onClick={() => restart(story)}
                                disabled={!story.can_restart || busy !== null}
                                className={`${commonClasses.buttonGhost} shrink-0 disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:text-gray-500 disabled:hover:border-gray-400`}
                            >
                                {busy === story.id ? 'Restarting…' : 'Restart'}
                            </button>
                        )}
                    </li>
                ))}
            </ul>
            {error && <p className="mt-2 text-xs text-red-600">{error}</p>}
        </div>
    );
};

export default AdventureProgress;
