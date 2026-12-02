function summary = timeTagIntegritySummary(state)
% Describe the integrity counts of a recording in one line.
%
% Parameters
% ----------
% state : struct
%     Counts from `newTimeTagIntegrity`.
%
% Returns
% -------
% summary : char
%     One line for the log.

    summary = sprintf( ...
        ['RF time tags: %d ensembles checked, %d corrupted, %d delayed ' ...
         '(%.2f s lost).'], ...
        state.nChecked, state.nCorrupted, state.nDelayed, state.lostTimeS ...
    );
end
