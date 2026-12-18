function state = newTimeTagIntegrity()
% Create an empty RF time-tag integrity state.
%
% Returns
% -------
% state : struct
%     Counts since the last restart:
%
%     - `nChecked`: ensembles whose time tags were checked.
%     - `nCorrupted`: ensembles whose channels disagree, or whose time steps back or
%       is shorter than possible.
%     - `nDelayed`: ensembles that were late, not counting the one after an expected
%       pause.
%     - `lostTimeS`: total time lost to the delayed ensembles [s].
%     - `lastCorrupted`: number of the last corrupted ensemble, counted from the
%       restart, or `0`.
%     - `ignoreNextDelay`: the next checked ensemble follows an expected pause, so
%       its delay is not counted.
%     - `skipNext`: the next checked ensemble is not judged at all. `setup` sets it,
%       because the first ensemble is partly acquired before time tagging is on.

    state = struct( ...
        'nChecked', 0, ...
        'nCorrupted', 0, ...
        'nDelayed', 0, ...
        'lostTimeS', 0, ...
        'lastCorrupted', 0, ...
        'ignoreNextDelay', false, ...
        'skipNext', false ...
    );
end
