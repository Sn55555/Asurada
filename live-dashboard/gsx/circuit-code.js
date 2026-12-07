// The UDP replay labels Spa differently from the on-disk F1 25 layout.
function circuitCode(id) {
  return id==='spa'?'spa_francorchamps':id;
}
function storedCircuitKey(keys,id) {
  const code=circuitCode(id);
  if(keys.has(code))return code;
  if(code==='spa_francorchamps' && keys.has('spa'))return 'spa';
  return null;
}
