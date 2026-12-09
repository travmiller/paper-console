import React, { useState, useEffect, useRef } from 'react';
import { INK_GRADIENTS } from '../constants';
import { useModuleTypes } from '../hooks/useModuleTypes';
import WiFiIcon from '../assets/WiFiIcon';
import WiFiOffIcon from '../assets/WiFiOffIcon';
import PrintIcon from '../assets/PrintIcon';
import ScheduleIcon from '../assets/ScheduleIcon';
import ArrowUpIcon from '../assets/ArrowUpIcon';
import ArrowDownIcon from '../assets/ArrowDownIcon';
import WarningIcon from '../assets/WarningIcon';
import { getModuleValidationIssueCount } from '../lib/moduleValidation';
import { scheduleRuleCount } from '../utils';

const ChannelList = ({
  settings,
  modules,
  triggerChannelPrint,
  triggerModulePrint,
  setShowScheduleModal,
  setShowModuleScheduleModal,
  swapChannels,
  setShowEditModuleModal,
  setEditingModule,
  moveModuleInChannel,
  assignModuleToChannel,
  reorderChannelModules,
  removeModuleFromChannel,
  setShowAddModuleModal,
  setShowCreateUnassignedModal,
  wifiStatus,
}) => {
  const { moduleTypes } = useModuleTypes();
  const listRefs = useRef({});
  const dragStateRef = useRef(null);
  const dragSuppressRef = useRef(false);
  const dragRafRef = useRef(null);
  const [dragState, setDragState] = useState(null);
  const [dropIndicator, setDropIndicator] = useState(null);
  const dropIndicatorRef = useRef(null);
  const indicatorByListRef = useRef(new Map());

  // Clock button on a module row. Brass with a rule count once the module has
  // its own schedule, matching the channel schedule button.
  const renderModuleScheduleButton = (moduleId, module) => {
    const count = scheduleRuleCount(module);
    const hasSchedules = count > 0;
    return (
      <button
        type='button'
        onClick={() => setShowModuleScheduleModal(moduleId)}
        className={`group/sched flex items-center gap-0.5 px-1.5 py-1 rounded border transition-all cursor-pointer ${
          hasSchedules ? 'bg-transparent' : 'border-gray-300 hover:border-black hover:bg-white'
        }`}
        style={hasSchedules ? { color: 'var(--color-brass)', borderColor: 'var(--color-brass)' } : {}}
        onMouseEnter={(e) => { if (hasSchedules) e.currentTarget.style.backgroundColor = 'var(--color-brass-10)'; }}
        onMouseLeave={(e) => { if (hasSchedules) e.currentTarget.style.backgroundColor = 'transparent'; }}
        aria-label={`Configure schedule for module ${module?.name || ''}`.trim()}
        title={hasSchedules ? `Scheduled on its own (${count} rule${count === 1 ? '' : 's'})` : 'Schedule this module'}>
        <ScheduleIcon
          className={`w-3 h-3 transition-colors ${hasSchedules ? '' : 'text-gray-600 group-hover/sched:text-black'}`}
          style={hasSchedules ? { color: 'var(--color-brass)' } : {}}
        />
        {hasSchedules && <span className='text-[10px] font-bold leading-none'>{count}</span>}
      </button>
    );
  };

  const isNonEmptyString = (v) => typeof v === 'string' && v.trim().length > 0;
  const hasVisibleRichText = (node) => {
    if (!node || typeof node !== 'object') return false;
    if (node.type === 'horizontalRule') return true;
    if (node.type === 'text') return typeof node.text === 'string' && node.text.trim().length > 0;
    if (!Array.isArray(node.content)) return false;
    return node.content.some((child) => hasVisibleRichText(child));
  };

  const moduleIsConfigured = (module) => {
    const cfg = module?.config || {};
    switch (module?.type) {
      case 'news':
        return isNonEmptyString(cfg.news_api_key);
      case 'rss':
        return (Array.isArray(cfg.sources) && cfg.sources.length > 0)
          || (Array.isArray(cfg.rss_feeds) && cfg.rss_feeds.some((f) => isNonEmptyString(String(f || ''))));
      case 'email':
        return isNonEmptyString(cfg.email_user) && isNonEmptyString(cfg.email_password);
      case 'slack':
        return isNonEmptyString(cfg.bot_token) && isNonEmptyString(cfg.app_token);
      case 'calendar':
        return Array.isArray(cfg.ical_sources) && cfg.ical_sources.some((s) => isNonEmptyString(s?.url));
      case 'webhook':
        return isNonEmptyString(cfg.url);
      case 'print_webhook':
        return Boolean(cfg.accept_text || cfg.accept_images || cfg.accept_json);
      case 'text':
        return hasVisibleRichText(cfg.content_doc);
      case 'weather':
        // Weather can use either module-level location OR global settings location.
        return isNonEmptyString(cfg.city_name) || isNonEmptyString(settings?.city_name);
      default:
        return true;
    }
  };

  const listIdForChannel = (pos) => `channel:${pos}`;

  const parseListId = (listId) => {
    if (listId === 'unassigned') return { type: 'unassigned' };
    if (listId?.startsWith('channel:')) {
      const position = Number(listId.split(':')[1]);
      if (Number.isFinite(position)) {
        return { type: 'channel', position };
      }
    }
    return null;
  };

  const buildModuleOrders = (moduleIds) => {
    const moduleOrders = {};
    moduleIds.forEach((id, idx) => {
      moduleOrders[id] = idx;
    });
    return moduleOrders;
  };

  const arrayMove = (list, fromIndex, toIndex) => {
    const next = [...list];
    const [item] = next.splice(fromIndex, 1);
    next.splice(toIndex, 0, item);
    return next;
  };

  const setDropIndicatorSafe = (indicator) => {
    setDropIndicator((prev) => {
      if (!indicator) return prev ? null : prev;
      if (
        prev &&
        prev.listId === indicator.listId &&
        prev.index === indicator.index &&
        Math.abs(prev.top - indicator.top) < 1
      ) {
        return prev;
      }
      return indicator;
    });
    dropIndicatorRef.current = indicator;
    if (indicator?.listId) {
      indicatorByListRef.current.set(indicator.listId, indicator);
    }
  };

  const computeIndicator = (listId, clientY) => {
    const container = listRefs.current[listId];
    if (!container) return null;
    const items = Array.from(container.querySelectorAll('[data-dnd-item="true"]'));
    const containerRect = container.getBoundingClientRect();

    if (items.length === 0) {
      return {
        listId,
        index: 0,
        top: Math.max(8, Math.floor(containerRect.height / 2)),
      };
    }

    let index = items.length;
    for (let i = 0; i < items.length; i += 1) {
      const rect = items[i].getBoundingClientRect();
      const midpoint = rect.top + rect.height / 2;
      if (clientY < midpoint) {
        index = i;
        break;
      }
    }

    let top;
    if (index === 0) {
      const firstRect = items[0].getBoundingClientRect();
      const gap = Math.max(0, firstRect.top - containerRect.top);
      top = firstRect.top - containerRect.top - gap / 2;
    } else if (index >= items.length) {
      const lastRect = items[items.length - 1].getBoundingClientRect();
      const gap = Math.max(0, containerRect.bottom - lastRect.bottom);
      top = lastRect.bottom - containerRect.top + gap / 2 - 1;
    } else {
      const prevRect = items[index - 1].getBoundingClientRect();
      const nextRect = items[index].getBoundingClientRect();
      const gap = Math.max(0, nextRect.top - prevRect.bottom);
      top = prevRect.bottom - containerRect.top + gap / 2 - 1;
    }

    const clampedTop = Math.max(6, Math.min(top, containerRect.height - 6));
    return { listId, index, top: clampedTop };
  };

  const handleDragStart = (event, payload) => {
    if (event.target.closest('[data-no-drag="true"]')) {
      event.preventDefault();
      return;
    }
    const dragRect = event.currentTarget?.getBoundingClientRect?.();
    payload.itemHeight = dragRect?.height || 44;
    dragSuppressRef.current = true;
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', payload.moduleId);
    dragStateRef.current = payload;
    setDragState(payload);
  };

  const handleDragOver = (event, listId) => {
    if (!dragStateRef.current) return;
    event.preventDefault();
    if (dragRafRef.current) return;
    const clientY = event.clientY;
    dragRafRef.current = requestAnimationFrame(() => {
      dragRafRef.current = null;
      const indicator = computeIndicator(listId, clientY);
      setDropIndicatorSafe(indicator);
      // no ghost preview
    });
  };

  const handleDragLeave = (event) => {
    if (!event.currentTarget.contains(event.relatedTarget)) {
      // Keep indicator until drag ends; avoids drop mismatch on fast moves.
    }
  };

  const handleDragEnd = () => {
    if (dragRafRef.current) {
      cancelAnimationFrame(dragRafRef.current);
      dragRafRef.current = null;
    }
    setDropIndicator(null);
    setDragState(null);
    dragStateRef.current = null;
    dropIndicatorRef.current = null;
    indicatorByListRef.current.clear();
    setTimeout(() => {
      dragSuppressRef.current = false;
    }, 0);
  };

  const getModuleIdsForList = (listId) => {
    const desc = parseListId(listId);
    if (!desc) return [];
    if (desc.type === 'unassigned') {
      return unassignedModules.map((module) => module.id);
    }
    return (channelModulesByPos[desc.position] || []).map((item) => item.module_id);
  };

  const openEditModule = (moduleId, module) => {
    if (dragSuppressRef.current) return;
    setShowEditModuleModal(moduleId);
    setEditingModule(JSON.parse(JSON.stringify(module)));
  };

  const handleDrop = (event, targetListId) => {
    event.preventDefault();
    const drag = dragStateRef.current;
    if (!drag) return;

    const cachedIndicator = indicatorByListRef.current.get(targetListId);
    const targetIndicator = cachedIndicator || computeIndicator(targetListId, event.clientY) || dropIndicator;
    const targetIndexRaw = targetIndicator ? targetIndicator.index : 0;
    const sourceListId = drag.listId;

    const sourceDesc = parseListId(sourceListId);
    const targetDesc = parseListId(targetListId);
    if (!sourceDesc || !targetDesc) {
      handleDragEnd();
      return;
    }

    if (sourceListId === targetListId) {
      const currentIds = getModuleIdsForList(sourceListId);
      const fromIndex = currentIds.indexOf(drag.moduleId);
      if (fromIndex === -1) {
        handleDragEnd();
        return;
      }
      let targetIndex = targetIndexRaw;
      if (targetIndex > fromIndex) targetIndex -= 1;
      if (targetIndex === fromIndex) {
        handleDragEnd();
        return;
      }
      const nextIds = arrayMove(currentIds, fromIndex, targetIndex);
      if (sourceDesc.type === 'unassigned') {
        setUnassignedModuleOrder(nextIds);
      } else {
        void reorderChannelModules(sourceDesc.position, buildModuleOrders(nextIds), { optimistic: true });
      }
      handleDragEnd();
      return;
    }

    if (sourceDesc.type === 'unassigned' && targetDesc.type === 'channel') {
      const destIds = getModuleIdsForList(targetListId);
      const insertIndex = Math.max(0, Math.min(targetIndexRaw, destIds.length));
      const nextDestIds = [...destIds];
      nextDestIds.splice(insertIndex, 0, drag.moduleId);
      setUnassignedModuleOrder((prev) => prev.filter((id) => id !== drag.moduleId));
      handleDragEnd();
      void (async () => {
        const assigned = await assignModuleToChannel(targetDesc.position, drag.moduleId, insertIndex, { silent: true, optimistic: true });
        if (!assigned) return;
        await reorderChannelModules(targetDesc.position, buildModuleOrders(nextDestIds), { optimistic: true });
      })();
      return;
    }

    if (sourceDesc.type === 'channel' && targetDesc.type === 'unassigned') {
      const insertIndex = Math.max(0, Math.min(targetIndexRaw, unassignedModules.length));
      setUnassignedModuleOrder((prev) => {
        const next = prev.filter((id) => id !== drag.moduleId);
        next.splice(insertIndex, 0, drag.moduleId);
        return next;
      });
      void removeModuleFromChannel(sourceDesc.position, drag.moduleId, { silent: true, optimistic: true });
      handleDragEnd();
      return;
    }

    if (sourceDesc.type === 'channel' && targetDesc.type === 'channel') {
      const destIds = getModuleIdsForList(targetListId);
      const insertIndex = Math.max(0, Math.min(targetIndexRaw, destIds.length));
      const nextDestIds = [...destIds];
      nextDestIds.splice(insertIndex, 0, drag.moduleId);
      handleDragEnd();
      void (async () => {
        const removed = await removeModuleFromChannel(sourceDesc.position, drag.moduleId, { silent: true, optimistic: true });
        if (!removed) return;
        const assigned = await assignModuleToChannel(targetDesc.position, drag.moduleId, insertIndex, { silent: true, optimistic: true });
        if (!assigned) return;
        await reorderChannelModules(targetDesc.position, buildModuleOrders(nextDestIds), { optimistic: true });
      })();
      return;
    }

    handleDragEnd();
  };

  const channelModulesByPos = (() => {
    const result = {};
    for (let pos = 1; pos <= 8; pos += 1) {
      const channel = settings.channels?.[pos] || { modules: [] };
      const channelModules = (channel.modules || [])
        .map((assignment) => ({
          ...assignment,
          module: modules[assignment.module_id],
        }))
        .filter((item) => item.module)
        .sort((a, b) => a.order - b.order);
      result[pos] = channelModules;
    }
    return result;
  })();

  // Find modules that aren't assigned to any channel
  const unassignedModulesRaw = (() => {
    const assignedModuleIds = new Set();
    Object.values(settings.channels || {}).forEach((channel) => {
      (channel.modules || []).forEach((assignment) => {
        assignedModuleIds.add(assignment.module_id);
      });
    });

    return Object.values(modules || {}).filter((module) => !assignedModuleIds.has(module.id));
  })();

  // Track display order of unassigned modules
  const [unassignedModuleOrder, setUnassignedModuleOrder] = useState([]);

  const unassignedModuleIds = unassignedModulesRaw.map((module) => module.id);
  const unassignedModuleSet = new Set(unassignedModuleIds);
  
  useEffect(() => {
    setUnassignedModuleOrder((prevOrder) => {
      const currentSet = new Set(unassignedModuleIds);
      const filtered = prevOrder.filter((id) => currentSet.has(id));
      const filteredSet = new Set(filtered);
      const missing = unassignedModuleIds.filter((id) => !filteredSet.has(id));
      if (missing.length === 0 && filtered.length === prevOrder.length) {
        return prevOrder;
      }
      return [...filtered, ...missing];
    });
  }, [unassignedModuleIds]);

  // Get unassigned modules in display order
  const unassignedModules = unassignedModuleOrder
    .filter((id) => unassignedModuleSet.has(id))
    .map((id) => modules[id])
    .filter(Boolean);

  const moveUnassignedModule = (moduleId, direction) => {
    const currentIndex = unassignedModuleOrder.findIndex(id => id === moduleId);
    if (currentIndex === -1) return;
    
    const newOrder = [...unassignedModuleOrder];
    if (direction === 'up' && currentIndex > 0) {
      // Swap with previous
      [newOrder[currentIndex], newOrder[currentIndex - 1]] = 
        [newOrder[currentIndex - 1], newOrder[currentIndex]];
      setUnassignedModuleOrder(newOrder);
    } else if (direction === 'down' && currentIndex < newOrder.length - 1) {
      // Swap with next
      [newOrder[currentIndex], newOrder[currentIndex + 1]] = 
        [newOrder[currentIndex + 1], newOrder[currentIndex]];
      setUnassignedModuleOrder(newOrder);
    }
  };

  return (
    <div className='space-y-4'>
      <div className='space-y-4'>
        {[1, 2, 3, 4, 5, 6, 7, 8].map((pos) => {
          const channel = settings.channels?.[pos] || { modules: [] };
          const channelModules = channelModulesByPos[pos] || [];
          const listId = listIdForChannel(pos);

          // Use shared ink gradients
          const inkGradients = INK_GRADIENTS;
          
          return (
            <div key={pos} className='rounded-xl p-[4px] shadow-lg' style={{ background: inkGradients[pos - 1] }}>
              <div className='bg-bg-card rounded-lg p-4 flex flex-col h-full'>
              <div className='flex items-center justify-between mb-3 gap-4'>
                <div className='flex items-center gap-3 overflow-x-auto'>
                  <h3 className='font-bold text-black  text-lg tracking-tight'>
                    {pos}
                  </h3>
                  <div className='flex items-center gap-1'>
                    <button
                      type='button'
                      onClick={() => triggerChannelPrint(pos)}
                      className='group flex items-center justify-center px-2 py-1 rounded border-2 bg-transparent border-gray-300 hover:border-black hover:bg-white transition-all cursor-pointer'
                      aria-label={`Print channel ${pos}`}
                      title='Print Channel'>
                      <PrintIcon className='w-3.5 h-3.5 text-gray-600 group-hover:text-black transition-all' />
                    </button>
                    {(() => {
                      const scheduleCount = scheduleRuleCount(channel);
                      const hasSchedules = scheduleCount > 0;
                      return (
                        <button
                          type='button'
                          onClick={() => setShowScheduleModal(pos)}
                          className={`group flex items-center gap-1 px-2 py-1 rounded border-2 transition-all cursor-pointer ${
                            hasSchedules
                              ? 'bg-transparent shadow-sm'
                              : 'bg-transparent border-gray-300 hover:border-black hover:bg-white'
                          }`}
                          style={hasSchedules ? { color: 'var(--color-brass)', borderColor: 'var(--color-brass)' } : {}}
                          onMouseEnter={(e) => { if (hasSchedules) e.currentTarget.style.backgroundColor = 'var(--color-brass-10)'; }}
                          onMouseLeave={(e) => { if (hasSchedules) e.currentTarget.style.backgroundColor = 'transparent'; }}
                          aria-label={`Configure schedule for channel ${pos}`}
                          title='Configure Schedule'>
                          <ScheduleIcon className={`w-3.5 h-3.5 transition-all ${hasSchedules ? '' : 'text-gray-600 group-hover:text-black'}`} style={hasSchedules ? { color: 'var(--color-brass)' } : {}} />
                          <span className={`text-xs font-bold ${hasSchedules ? '' : 'text-gray-600 group-hover:text-black'}`} style={hasSchedules ? { color: 'var(--color-brass)' } : {}}>{scheduleCount}</span>
                        </button>
                      );
                    })()}
                  </div>
                </div>
                <div className='flex gap-1'>
                  <button
                    type='button'
                    onClick={(e) => {
                      e.preventDefault();
                      swapChannels(pos, pos - 1);
                    }}
                    disabled={pos === 1}
                    className='px-2 py-1 text-xs  border-2 border-gray-300 hover:border-black rounded text-gray-600 hover:text-black transition-colors disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer hover:bg-white'
                    aria-label={`Move channel ${pos} up`}
                    title='Move channel up'>
                    <ArrowUpIcon className='w-3 h-3' />
                  </button>
                  <button
                    type='button'
                    onClick={(e) => {
                      e.preventDefault();
                      swapChannels(pos, pos + 1);
                    }}
                    disabled={pos === 8}
                    className='px-2 py-1 text-xs  border-2 border-gray-300 hover:border-black rounded text-gray-600 hover:text-black transition-colors disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer hover:bg-white'
                    aria-label={`Move channel ${pos} down`}
                    title='Move channel down'>
                    <ArrowDownIcon className='w-3 h-3' />
                  </button>
                </div>
              </div>

              <div
                ref={(el) => {
                  listRefs.current[listId] = el;
                }}
                onDragOver={(event) => handleDragOver(event, listId)}
                onDragLeave={handleDragLeave}
                onDrop={(event) => handleDrop(event, listId)}
                data-drop-active={dropIndicator?.listId === listId}
                className='space-y-2 mb-2 flex-grow min-h-[36px] dnd-list'
                role='list'>
                {channelModules.map((item, idx) => (
                  <div
                    key={item.module_id}
                    className='flex items-center justify-between p-2 rounded-lg border-2 border-gray-600 hover:border-black group transition-all dnd-item cursor-pointer'
                    style={{ backgroundColor: 'var(--color-bg-card)' }}
                    onMouseEnter={(e) => e.currentTarget.style.setProperty('background-color', 'var(--color-bg-white)', 'important')}
                    onMouseLeave={(e) => e.currentTarget.style.setProperty('background-color', 'var(--color-bg-card)', 'important')}
                    onClick={() => openEditModule(item.module_id, modules[item.module_id])}
                    onDragOver={(event) => handleDragOver(event, listId)}
                    onDrop={(event) => handleDrop(event, listId)}
                    draggable
                    data-dnd-item="true"
                    data-dragging={dragState?.moduleId === item.module_id ? 'true' : 'false'}
                    onDragStart={(event) =>
                      handleDragStart(event, {
                        moduleId: item.module_id,
                        listId,
                        index: idx,
                      })}
                    onDragEnd={handleDragEnd}
                    role='listitem'>
                    <div className='flex-1 min-w-0 mr-2'>
                      {(() => {
                        const typeMeta = moduleTypes.find((t) => t.id === item.module.type);
                        const isOnline = typeMeta ? !typeMeta.offline : false;
                        const configured = moduleIsConfigured(item.module);
                        const showState = isOnline;
                        const needsSetup = showState && !configured;
                        const validationIssueCount = getModuleValidationIssueCount(item.module);
                        const hasMalformedConfig = validationIssueCount > 0;
                        const displayName = item.module.name?.trim() || '(unnamed module)';
                        const hasWifi = wifiStatus?.connected;
                        
                        // Determine icon color:
                        // - Red: No WiFi
                        // - Brass: WiFi connected but needs setup
                        // - Grey: WiFi connected and configured
                        let iconColor = 'var(--color-text-muted)'; // Default grey
                        if (!hasWifi) {
                          iconColor = 'var(--color-error)'; // Red for no WiFi
                        } else if (needsSetup) {
                          iconColor = 'var(--color-brass)'; // Brass for needs setup
                        }

                        return (
                          <>
                      <div className='flex items-center gap-1 min-w-0'>
                        <div className='text-sm font-bold text-black truncate flex-1 min-w-0'>{displayName}</div>
                        {hasMalformedConfig && (
                          <span
                            className='inline-flex items-center gap-0.5 text-[9px] font-bold tracking-wide uppercase shrink-0'
                            style={{ color: 'var(--color-error)' }}
                            title={`Malformed config: ${validationIssueCount} issue${validationIssueCount === 1 ? '' : 's'}`}>
                            <WarningIcon className='w-3 h-3' />
                            Malformed
                          </span>
                        )}
                      </div>
                      <div
                        className={`text-[10px]  truncate flex items-baseline gap-1 ${
                          needsSetup ? '' : 'text-gray-700'
                        }`}
                        style={needsSetup ? { color: 'var(--color-brass)' } : {}}>
                        {isOnline && (
                          hasWifi ? (
                            <WiFiIcon className="w-2.5 h-2.5 flex-shrink-0 group-hover:text-black transition-colors" style={{ transform: 'translateY(0.125rem)', color: iconColor }} />
                          ) : (
                            <WiFiOffIcon className="w-2.5 h-2.5 flex-shrink-0" style={{ transform: 'translateY(0.125rem)', color: 'var(--color-error)' }} />
                          )
                        )}
                        <span className="truncate font-mono group-hover:text-black transition-colors" style={{ color: 'var(--color-text-muted)' }}>{typeMeta?.label?.toUpperCase()}</span>
                      </div>
                          </>
                        );
                      })()}
                    </div>
                    <div className='flex gap-2 items-center' onClick={(e) => e.stopPropagation()} data-no-drag="true">
                      <button
                        type='button'
                        onClick={() => triggerModulePrint(item.module_id)}
                        className='px-1.5 py-1 rounded border border-gray-300 hover:border-black hover:bg-white transition-all cursor-pointer'
                        aria-label={`Print module ${item.module.name}`}
                        title='Print this module'>
                        <PrintIcon className='w-3 h-3 text-gray-600 hover:text-black transition-colors' />
                      </button>
                      {renderModuleScheduleButton(item.module_id, item.module)}
                      <div className='flex flex-col gap-0.5'>
                        <button
                          type='button'
                          onClick={() => moveModuleInChannel(pos, item.module_id, 'up')}
                          disabled={idx === 0}
                          className='px-1 py-0.5 text-[10px] leading-none disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer'
                          aria-label={`Move module ${item.module.name} up in channel ${pos}`}
                          onMouseEnter={(e) => {
                            const icon = e.currentTarget.querySelector('svg');
                            if (icon) icon.style.color = 'var(--color-text-main)';
                          }}
                          onMouseLeave={(e) => {
                            const icon = e.currentTarget.querySelector('svg');
                            if (icon) icon.style.color = 'var(--color-text-muted)';
                          }}>
                          <ArrowUpIcon className='w-2.5 h-2.5 transition-colors' style={{ color: 'var(--color-text-muted)' }} />
                        </button>
                        <button
                          type='button'
                          onClick={() => moveModuleInChannel(pos, item.module_id, 'down')}
                          disabled={idx === channelModules.length - 1}
                          className='px-1 py-0.5 text-[10px] leading-none disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer'
                          aria-label={`Move module ${item.module.name} down in channel ${pos}`}
                          onMouseEnter={(e) => {
                            const icon = e.currentTarget.querySelector('svg');
                            if (icon) icon.style.color = 'var(--color-text-main)';
                          }}
                          onMouseLeave={(e) => {
                            const icon = e.currentTarget.querySelector('svg');
                            if (icon) icon.style.color = 'var(--color-text-muted)';
                          }}>
                          <ArrowDownIcon className='w-2.5 h-2.5 transition-colors' style={{ color: 'var(--color-text-muted)' }} />
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
                {dropIndicator?.listId === listId && (
                  <div className='dnd-indicator' style={{ top: dropIndicator.top }} />
                )}
              </div>

                <div className='mt-auto'>
                  <button
                    type='button'
                    onClick={() => setShowAddModuleModal(pos)}
                    onDragOver={(event) => handleDragOver(event, listId)}
                    onDrop={(event) => handleDrop(event, listId)}
                    className='w-full px-2 py-3 bg-transparent border-2 border-dashed border-gray-400 hover:border-black rounded-lg text-gray-600 hover:text-black transition-all text-xs  font-bold tracking-wider cursor-pointer'
                    style={{ backgroundColor: 'transparent' }}
                    onMouseEnter={(e) => e.currentTarget.style.backgroundColor = 'var(--color-bg-white)'}
                    onMouseLeave={(e) => e.currentTarget.style.backgroundColor = 'transparent'}
                    title='Add a module to this channel'>
                  + ADD MODULE
                </button>
              </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Unassigned Modules Section */}
      <div className='mt-8'>
        <h3 className='text-lg font-bold text-black mb-4 tracking-tight border-b-2 border-dashed border-gray-300 pb-2'>UNASSIGNED MODULES</h3>
        <div
          ref={(el) => {
            listRefs.current.unassigned = el;
          }}
          onDragOver={(event) => handleDragOver(event, 'unassigned')}
          onDragLeave={handleDragLeave}
          onDrop={(event) => handleDrop(event, 'unassigned')}
          data-drop-active={dropIndicator?.listId === 'unassigned'}
          className='space-y-2 min-h-[36px] dnd-list'
          role='list'>
          {unassignedModules.length === 0 ? (
            <div className='text-sm text-gray-500 italic py-4'>
              No unassigned modules. Create a module below or assign existing modules to channels.
            </div>
          ) : (
            unassignedModules.map((module, idx) => {
              const typeMeta = moduleTypes.find((t) => t.id === module.type);
              const isOnline = typeMeta ? !typeMeta.offline : false;
              const configured = moduleIsConfigured(module);
              const needsSetup = isOnline && !configured;
              const validationIssueCount = getModuleValidationIssueCount(module);
              const hasMalformedConfig = validationIssueCount > 0;
              const displayName = module.name?.trim() || '(unnamed module)';
              const hasWifi = wifiStatus?.connected;
              
              let iconColor = 'var(--color-text-muted)';
              if (!hasWifi) {
                iconColor = 'var(--color-error)';
              } else if (needsSetup) {
                iconColor = 'var(--color-brass)';
              }

              return (
                <div
                  key={module.id}
                  className='flex items-center justify-between p-3 rounded-lg border-2 border-gray-600 hover:border-black group transition-all dnd-item cursor-pointer'
                  style={{ backgroundColor: 'var(--color-bg-card)' }}
                  onMouseEnter={(e) => e.currentTarget.style.setProperty('background-color', 'var(--color-bg-white)', 'important')}
                  onMouseLeave={(e) => e.currentTarget.style.setProperty('background-color', 'var(--color-bg-card)', 'important')}
                  onClick={() => openEditModule(module.id, module)}
                  onDragOver={(event) => handleDragOver(event, 'unassigned')}
                  onDrop={(event) => handleDrop(event, 'unassigned')}
                  draggable
                  data-dnd-item="true"
                  data-dragging={dragState?.moduleId === module.id ? 'true' : 'false'}
                  onDragStart={(event) =>
                    handleDragStart(event, {
                      moduleId: module.id,
                      listId: 'unassigned',
                      index: idx,
                    })}
                  onDragEnd={handleDragEnd}
                  role='listitem'>
                  <div className='flex-1 min-w-0 mr-2'>
                    <div className='flex items-center gap-1 min-w-0'>
                      <div className='text-sm font-bold text-black truncate flex-1 min-w-0'>{displayName}</div>
                      {hasMalformedConfig && (
                        <span
                          className='inline-flex items-center gap-0.5 text-[9px] font-bold tracking-wide uppercase shrink-0'
                          style={{ color: 'var(--color-error)' }}
                          title={`Malformed config: ${validationIssueCount} issue${validationIssueCount === 1 ? '' : 's'}`}>
                          <WarningIcon className='w-3 h-3' />
                          Malformed
                        </span>
                      )}
                    </div>
                    <div
                      className={`text-[10px] truncate flex items-baseline gap-1 ${
                        needsSetup ? '' : 'text-gray-700'
                      }`}
                      style={needsSetup ? { color: 'var(--color-brass)' } : {}}>
                      {isOnline && (
                        hasWifi ? (
                          <WiFiIcon className="w-2.5 h-2.5 flex-shrink-0 group-hover:text-black transition-colors" style={{ transform: 'translateY(0.125rem)', color: iconColor }} />
                        ) : (
                          <WiFiOffIcon className="w-2.5 h-2.5 flex-shrink-0" style={{ transform: 'translateY(0.125rem)', color: 'var(--color-error)' }} />
                        )
                      )}
                      <span className="truncate font-mono group-hover:text-black transition-colors" style={{ color: 'var(--color-text-muted)' }}>{typeMeta?.label?.toUpperCase()}</span>
                    </div>
                  </div>
                  <div className='flex gap-2 items-center' onClick={(e) => e.stopPropagation()} data-no-drag="true">
                    <button
                      type='button'
                      onClick={() => triggerModulePrint(module.id)}
                      className='px-1.5 py-1 rounded border border-gray-300 hover:border-black hover:bg-white transition-all cursor-pointer'
                      aria-label={`Print module ${module.name}`}
                      title='Print this module'>
                      <PrintIcon className='w-3 h-3 text-gray-600 hover:text-black transition-colors' />
                    </button>
                    {renderModuleScheduleButton(module.id, module)}
                    <div className='flex flex-col gap-0.5'>
                      <button
                        type='button'
                        onClick={() => moveUnassignedModule(module.id, 'up')}
                        disabled={unassignedModules.findIndex(m => m.id === module.id) === 0}
                        className='px-1 py-0.5 text-[10px] leading-none disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer'
                        aria-label={`Move unassigned module ${module.name} up`}
                        onMouseEnter={(e) => {
                          const icon = e.currentTarget.querySelector('svg');
                          if (icon) icon.style.color = 'var(--color-text-main)';
                        }}
                        onMouseLeave={(e) => {
                          const icon = e.currentTarget.querySelector('svg');
                          if (icon) icon.style.color = 'var(--color-text-muted)';
                        }}>
                        <ArrowUpIcon className='w-2.5 h-2.5 transition-colors' style={{ color: 'var(--color-text-muted)' }} />
                      </button>
                      <button
                        type='button'
                        onClick={() => moveUnassignedModule(module.id, 'down')}
                        disabled={unassignedModules.findIndex(m => m.id === module.id) === unassignedModules.length - 1}
                        className='px-1 py-0.5 text-[10px] leading-none disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer'
                        aria-label={`Move unassigned module ${module.name} down`}
                        onMouseEnter={(e) => {
                          const icon = e.currentTarget.querySelector('svg');
                          if (icon) icon.style.color = 'var(--color-text-main)';
                        }}
                        onMouseLeave={(e) => {
                          const icon = e.currentTarget.querySelector('svg');
                          if (icon) icon.style.color = 'var(--color-text-muted)';
                        }}>
                        <ArrowDownIcon className='w-2.5 h-2.5 transition-colors' style={{ color: 'var(--color-text-muted)' }} />
                      </button>
                    </div>
                  </div>
                </div>
              );
            })
          )}
          {dropIndicator?.listId === 'unassigned' && (
            <div className='dnd-indicator' style={{ top: dropIndicator.top }} />
          )}
        </div>
        
        {/* Add Unassigned Module Button */}
        <div className='mt-4'>
          <button
            type='button'
            onClick={() => {
              if (setShowCreateUnassignedModal) {
                setShowCreateUnassignedModal(true);
              }
            }}
            className='w-full px-2 py-3 bg-transparent border-2 border-dashed border-gray-400 hover:border-black rounded-lg text-gray-600 hover:text-black transition-all text-xs font-bold tracking-wider cursor-pointer'
            style={{ backgroundColor: 'transparent' }}
            onMouseEnter={(e) => e.currentTarget.style.backgroundColor = 'var(--color-bg-white)'}
            onMouseLeave={(e) => e.currentTarget.style.backgroundColor = 'transparent'}
            title='Add a new unassigned module'>
            + ADD MODULE
          </button>
        </div>
      </div>
    </div>
  );
};

export default ChannelList;
