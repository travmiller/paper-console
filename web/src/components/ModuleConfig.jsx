import React from 'react';
import SchemaForm from './SchemaForm';
import JsonTextarea from './JsonTextarea';
import { commonClasses } from '../design-tokens';
import { useModuleTypes } from '../hooks/useModuleTypes';

const ModuleConfig = ({
  module,
  updateConfig,
  isNew = false,
  validationErrors = {},
  showValidation = false,
  onUserInteraction = () => {},
}) => {
  const { moduleTypes, loading } = useModuleTypes();
  const config = module.config || {};

  const typeDef = moduleTypes.find((t) => t.id === module.type);
  const configSchema = typeDef?.configSchema;
  const uiSchema = typeDef?.uiSchema;

  if (configSchema) {
    const handleSchemaChange = (newConfig) => {
      Object.keys(newConfig).forEach((key) => {
        if (newConfig[key] !== config[key]) {
          updateConfig(key, newConfig[key]);
        }
      });
    };

    return (
      <SchemaForm
        schema={configSchema}
        uiSchema={uiSchema}
        formData={config}
        onChange={handleSchemaChange}
        moduleId={module.id}
        moduleType={module.type}
        moduleName={module.name}
        isNew={isNew}
        validationErrors={validationErrors}
        showValidation={showValidation}
        onUserInteraction={onUserInteraction}
      />
    );
  }

  if (loading) {
    return <p className='f-h'>Loading settings…</p>;
  }

  // Modules without a schema: edit the raw settings.
  return (
    <div className='space-y-3'>
      <p className={`${commonClasses.textSubtle} mb-2`}>
        This module has no settings form. You can edit its raw settings below.
      </p>
      <JsonTextarea config={config} updateConfig={(key, val) => updateConfig(key, val)} />
    </div>
  );
};

export default ModuleConfig;
