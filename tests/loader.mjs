export async function resolve(specifier, context, nextResolve) {
  try {
    return await nextResolve(specifier, context);
  } catch (err) {
    if (err.code === 'ERR_MODULE_NOT_FOUND' && (specifier.startsWith('./') || specifier.startsWith('../'))) {
      const parentURL = context.parentURL;
      if (parentURL) {
        for (const ext of ['.ts', '.tsx', '.js', '/index.ts', '/index.js']) {
          try {
            const candidate = specifier + ext;
            return await nextResolve(candidate, context);
          } catch {}
        }
      }
    }
    throw err;
  }
}
