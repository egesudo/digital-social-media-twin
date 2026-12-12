// Single import point for the (vendored, build-free) view library:
// Preact for components + htm for JSX-like templates without a compile step.
import { Fragment, createContext, h, render } from '../../vendor/preact.mjs';
import {
  useCallback, useContext, useEffect, useId, useMemo, useRef, useState,
} from '../../vendor/preact-hooks.mjs';
import htm from '../../vendor/htm.mjs';

export const html = htm.bind(h);
export {
  Fragment, createContext, h, render,
  useCallback, useContext, useEffect, useId, useMemo, useRef, useState,
};
