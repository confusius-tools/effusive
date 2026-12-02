function bytes = metaIntegrityBytes(state)
% Pack the time-tag integrity counts for `cf_meta`, bytes 45 to 60.
%
% Parameters
% ----------
% state : struct
%     Counts from `effusive.rf.newTimeTagIntegrity`.
%
% Returns
% -------
% bytes : uint8
%     Row vector of 16 bytes: uint32 corrupted ensembles, uint32 delayed
%     ensembles, float32 time lost [s], uint32 last corrupted ensemble.

    bytes = [ ...
        typecast(uint32(state.nCorrupted), 'uint8'), ...
        typecast(uint32(state.nDelayed), 'uint8'), ...
        typecast(single(state.lostTimeS), 'uint8'), ...
        typecast(uint32(state.lastCorrupted), 'uint8') ...
    ];
end
