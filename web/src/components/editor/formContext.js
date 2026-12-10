import { createContext, useContext } from 'react';

/** What a settings form shares with its fields and widgets (see SchemaForm). */
export const FormContext = createContext(null);
export const useForm = () => useContext(FormContext);
