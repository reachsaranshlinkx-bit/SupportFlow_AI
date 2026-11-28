/**
 * SupportFlow AI — Test Environment Mock DOM Setup for React 19 in Node.js.
 *
 * Provides a lightweight, spec-compliant DOM mock environment so that React 19
 * client rendering, controlled inputs (trackValueOnNode / isInputEventSupported),
 * and Radix UI portals function accurately without heavy dependencies.
 */

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

export class MockCSSStyleDeclaration {
  [key: string]: unknown;
  private _styles: Record<string, string> = {};

  setProperty(name: string, value: string): void {
    this._styles[name] = String(value);
    this[name] = String(value);
  }

  removeProperty(name: string): void {
    delete this._styles[name];
    delete this[name];
  }

  getPropertyValue(name: string): string {
    return this._styles[name] || '';
  }
}

export interface MockTextNode {
  nodeType: number;
  nodeValue: string;
  textContent: string;
  parentNode: MockElement | null;
}

export type MockNode = MockElement | MockTextNode;

export class MockElement {
  nodeType = 1;
  tagName = 'DIV';
  style = new MockCSSStyleDeclaration();
  childNodes: MockNode[] = [];
  parentNode: MockElement | null = null;
  ownerDocument: unknown;
  attributes: Record<string, string> = {};
  disabled = false;
  type = '';
  id = '';

  private _value = '';
  private _checked = false;
  private listeners: Map<string, Set<(e: Event) => void>> = new Map();

  get value(): string {
    return this._value;
  }

  set value(val: string) {
    this._value = String(val ?? '');
  }

  get checked(): boolean {
    return this._checked;
  }

  set checked(val: boolean) {
    this._checked = Boolean(val);
  }

  get children(): MockElement[] {
    return this.childNodes.filter(
      (c): c is MockElement => 'nodeType' in c && c.nodeType === 1
    );
  }

  get classList() {
    return {
      add: (...classes: string[]) => {
        const cur = (this.attributes['class'] || '').split(/\s+/).filter(Boolean);
        for (const c of classes) {
          if (!cur.includes(c)) cur.push(c);
        }
        this.attributes['class'] = cur.join(' ');
      },
      remove: (...classes: string[]) => {
        const cur = (this.attributes['class'] || '').split(/\s+/).filter(Boolean);
        this.attributes['class'] = cur.filter((c) => !classes.includes(c)).join(' ');
      },
      contains: (c: string) => {
        return (this.attributes['class'] || '').split(/\s+/).includes(c);
      },
    };
  }

  remove(): void {
    if (this.parentNode) {
      this.parentNode.removeChild(this);
    }
  }

  contains(other: MockNode | null): boolean {
    if (!other) return false;
    let curr: MockNode | null = other;
    while (curr) {
      if (curr === this) return true;
      curr = 'parentNode' in curr ? curr.parentNode : null;
    }
    return false;
  }

  getRootNode(): MockElement {
    let parent = this.parentNode;
    if (!parent) return this;
    while (parent.parentNode) {
      parent = parent.parentNode;
    }
    return parent;
  }

  getBoundingClientRect() {
    return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, x: 0, y: 0 };
  }

  hasAttribute(name: string): boolean {
    return name in this.attributes;
  }

  hasPointerCapture(): boolean {
    return false;
  }
  setPointerCapture(): void { }
  releasePointerCapture(): void { }
  scrollIntoView(): void { }
  focus(): void { }
  blur(): void { }

  click(): void {
    this.dispatchEvent(new Event('click', { bubbles: true }));
  }

  get nodeName(): string {
    return this.tagName;
  }

  get firstChild(): MockNode | null {
    return this.childNodes[0] ?? null;
  }

  get nextSibling(): MockNode | null {
    if (!this.parentNode) return null;
    const idx = this.parentNode.childNodes.indexOf(this);
    if (idx === -1 || idx + 1 >= this.parentNode.childNodes.length) return null;
    return this.parentNode.childNodes[idx + 1];
  }

  get textContent(): string {
    return this.childNodes
      .map((child) => ('textContent' in child && child.textContent ? child.textContent : ''))
      .join('');
  }

  set textContent(val: string) {
    this.childNodes = val
      ? [{ nodeType: 3, nodeValue: val, textContent: val, parentNode: this }]
      : [];
  }

  setAttribute(name: string, val: string): void {
    const strVal = String(val);
    this.attributes[name] = strVal;
    if (name === 'id') this.id = strVal;
    if (name === 'type') this.type = strVal;
    if (name === 'disabled') this.disabled = true;
    if (name === 'value') this._value = strVal;
  }

  getAttribute(name: string): string | null {
    return name in this.attributes ? this.attributes[name] : null;
  }

  removeAttribute(name: string): void {
    delete this.attributes[name];
    if (name === 'disabled') this.disabled = false;
  }

  appendChild(child: MockNode): MockNode {
    if (child.parentNode) {
      child.parentNode.removeChild(child);
    }
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }

  removeChild(child: MockNode): MockNode {
    const idx = this.childNodes.indexOf(child);
    if (idx !== -1) {
      this.childNodes.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }

  insertBefore(newChild: MockNode, refChild: MockNode | null): MockNode {
    if (newChild.parentNode) {
      newChild.parentNode.removeChild(newChild);
    }
    newChild.parentNode = this;
    if (!refChild) {
      this.childNodes.push(newChild);
      return newChild;
    }
    const idx = this.childNodes.indexOf(refChild);
    if (idx === -1) {
      this.childNodes.push(newChild);
    } else {
      this.childNodes.splice(idx, 0, newChild);
    }
    return newChild;
  }

  insertAdjacentElement(position: string, element: MockElement): MockElement {
    if (position === 'afterbegin') {
      this.insertBefore(element, this.firstChild);
    } else if (position === 'beforeend') {
      this.appendChild(element);
    } else if (position === 'beforebegin') {
      this.parentNode?.insertBefore(element, this);
    } else if (position === 'afterend') {
      this.parentNode?.insertBefore(element, this.nextSibling);
    }
    return element;
  }

  querySelectorAll(): MockElement[] {
    return [];
  }

  getElementsByTagName(tag: string): MockElement[] {
    const t = tag.toUpperCase();
    const res: MockElement[] = [];
    function search(node: MockElement) {
      if (node.tagName === t) res.push(node);
      for (const child of node.childNodes) {
        if ('nodeType' in child && child.nodeType === 1) search(child as MockElement);
      }
    }
    search(this);
    return res;
  }

  addEventListener(type: string, listener: (e: Event) => void): void {
    if (!this.listeners.has(type)) {
      this.listeners.set(type, new Set());
    }
    this.listeners.get(type)!.add(listener);
  }

  removeEventListener(type: string, listener: (e: Event) => void): void {
    this.listeners.get(type)?.delete(listener);
  }

  dispatchEvent(event: Event): boolean {
    let propagationStopped = false;
    const origStop = event.stopPropagation?.bind(event);
    Object.defineProperty(event, 'target', { value: this, configurable: true });
    Object.defineProperty(event, 'stopPropagation', {
      value: () => {
        propagationStopped = true;
        origStop?.();
      },
      configurable: true,
    });

    const invokeOn = (node: MockElement) => {
      Object.defineProperty(event, 'currentTarget', { value: node, configurable: true });
      const set = node.listeners.get(event.type);
      if (set) {
        for (const l of set) {
          l(event);
        }
      }
    };

    invokeOn(this);
    let ancestor = this.parentNode;
    while (ancestor && event.bubbles && !propagationStopped) {
      invokeOn(ancestor);
      ancestor = ancestor.parentNode;
    }
    return !event.defaultPrevented;
  }
}

export class MockDocument {
  nodeType = 9;
  defaultView = globalThis;
  activeElement: unknown = null;
  visibilityState = 'visible';
  cookie = '';
  oninput: unknown = null;
  onchange: unknown = null;
  onkeydown: unknown = null;
  onkeyup: unknown = null;
  onclick: unknown = null;
  onpointerdown: unknown = null;
  onpointerup: unknown = null;
  documentElement: MockElement;
  head: MockElement;
  body: MockElement;
  private listeners: Map<string, Set<(e: Event) => void>> = new Map();

  constructor() {
    this.documentElement = this.createElement('html');
    this.head = this.createElement('head');
    this.body = this.createElement('body');
    this.documentElement.appendChild(this.head);
    this.documentElement.appendChild(this.body);
  }

  createComment() {
    return { nodeType: 8 };
  }

  createElement(tag: string): MockElement {
    const el = new MockElement();
    el.tagName = tag.toUpperCase();
    el.ownerDocument = this;
    return el;
  }

  createElementNS(_ns: string, tag: string): MockElement {
    return this.createElement(tag);
  }

  createTextNode(text: string): MockTextNode {
    return { nodeType: 3, nodeValue: text, textContent: text, parentNode: null };
  }

  querySelectorAll(): MockElement[] {
    return [];
  }

  getElementsByTagName(tag: string): MockElement[] {
    const t = tag.toUpperCase();
    const res: MockElement[] = [];
    function search(node: MockElement) {
      if (node.tagName === t) res.push(node);
      for (const child of node.childNodes) {
        if ('nodeType' in child && child.nodeType === 1) search(child as MockElement);
      }
    }
    search(this.documentElement);
    return res;
  }

  createRange() {
    return {
      setStart(): void { },
      setEnd(): void { },
      commonAncestorContainer: this.body,
      getBoundingClientRect() {
        return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, x: 0, y: 0 };
      },
      getClientRects() {
        return [];
      },
    };
  }

  getSelection() {
    return {
      removeAllRanges(): void { },
      addRange(): void { },
    };
  }

  addEventListener(type: string, listener: (e: Event) => void): void {
    if (!this.listeners.has(type)) {
      this.listeners.set(type, new Set());
    }
    this.listeners.get(type)!.add(listener);
  }

  removeEventListener(type: string, listener: (e: Event) => void): void {
    this.listeners.get(type)?.delete(listener);
  }

  dispatchEvent(event: Event): boolean {
    const set = this.listeners.get(event.type);
    if (set) {
      for (const l of set) {
        l(event);
      }
    }
    return true;
  }
}

export const mockDoc = new MockDocument();

(globalThis as unknown as { Element: unknown }).Element = MockElement;
(globalThis as unknown as { HTMLElement: unknown }).HTMLElement = MockElement;
(globalThis as unknown as { Node: unknown }).Node = MockElement;
(globalThis as unknown as { HTMLIFrameElement: unknown }).HTMLIFrameElement = class extends MockElement { };
(globalThis as unknown as { HTMLTextAreaElement: unknown }).HTMLTextAreaElement = class extends MockElement { };
(globalThis as unknown as { HTMLInputElement: unknown }).HTMLInputElement = class extends MockElement { };
(globalThis as unknown as { PointerEvent: unknown }).PointerEvent = class PointerEvent extends Event {
  button = 0;
  ctrlKey = false;
  pointerType = 'mouse';
};

(globalThis as unknown as { requestAnimationFrame: unknown }).requestAnimationFrame = (
  cb: (time: number) => void
) => setTimeout(() => cb(Date.now()), 0);
(globalThis as unknown as { cancelAnimationFrame: unknown }).cancelAnimationFrame = (id: unknown) =>
  clearTimeout(id as NodeJS.Timeout);

(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
  observe(): void { }
  unobserve(): void { }
  disconnect(): void { }
};

(globalThis as unknown as { MutationObserver: unknown }).MutationObserver = class {
  observe(): void { }
  unobserve(): void { }
  disconnect(): void { }
};

const mockWinListeners = new Map<string, Set<(e: Event) => void>>();
const mockHistory = {
  state: null as unknown,

  pushState(data: unknown): void {
    this.state = data;
  },

  replaceState(data: unknown): void {
    this.state = data;
  },
};
const g = globalThis as unknown as {
  document: unknown;
  window: unknown;
  self: unknown;
  history: unknown;
  getComputedStyle: (el: MockElement) => MockCSSStyleDeclaration;
  addEventListener: (type: string, listener: (e: Event) => void) => void;
  removeEventListener: (type: string, listener: (e: Event) => void) => void;
  dispatchEvent: (event: Event) => boolean;
};

g.addEventListener = (type: string, listener: (e: Event) => void) => {
  if (!mockWinListeners.has(type)) {
    mockWinListeners.set(type, new Set());
  }
  mockWinListeners.get(type)!.add(listener);
};
g.removeEventListener = (type: string, listener: (e: Event) => void) => {
  mockWinListeners.get(type)?.delete(listener);
};
g.dispatchEvent = (event: Event) => {
  const set = mockWinListeners.get(event.type);
  if (set) {
    for (const l of set) l(event);
  }
  return true;
};

g.document = mockDoc;
g.window = globalThis;
g.self = globalThis;
g.history = mockHistory;
g.getComputedStyle = (el: MockElement) => el.style;

/**
 * Invokes the MockElement prototype value setter to simulate user typing,
 * bypassing React's instance-level tracker so updateValueIfChanged detects a change.
 */
export function setNativeValue(element: MockElement, value: string): void {
  const prototype = Object.getPrototypeOf(element);
  const descriptor = Object.getOwnPropertyDescriptor(prototype, 'value');
  if (descriptor?.set) {
    descriptor.set.call(element, value);
  } else {
    element.value = value;
  }
}

/**
 * Creates a deterministic deferred promise for controlling async network resolution in tests.
 */
export function createDeferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}
