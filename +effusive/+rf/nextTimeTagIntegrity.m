function [state, logLine] = nextTimeTagIntegrity(state, report)
% Fold the time-tag report of one ensemble into the integrity counts.
%
% Parameters
% ----------
% state : struct
%     Counts from `newTimeTagIntegrity`.
% report : struct
%     Result of `echoframe_mex('time_tag_report')` for the ensemble.
%
% Returns
% -------
% state : struct
%     Updated counts.
% logLine : char
%     One line for the log, or empty when the ensemble was healthy or the line was
%     suppressed.
%
% Notes
% -----
% A pause such as a freeze makes the next ensemble late by design. When
% `state.ignoreNextDelay` is set, a delay of the next checked ensemble is not
% counted, and the flag is cleared whatever that ensemble looked like. A corrupted
% ensemble is always counted. A stall inside the ensemble that follows a pause is
% lost along with the gap, which is rare enough not to matter.
%
% A delay within the drift between the Vantage's clocks is not counted (see
% `withinClockDrift`).
%
% Events are logged in full for the first 20 of each kind and then every 100th, so
% that a persistent fault does not flood the log. They are all counted.

    arguments
        state (1, 1) struct
        report (1, 1) struct
    end

    LOG_FIRST = 20;
    LOG_EVERY = 100;
    logLine = '';
    if ~report.checked
        return
    end

    state.nChecked = state.nChecked + 1;
    ignoreDelay = state.ignoreNextDelay;
    state.ignoreNextDelay = false;

    if report.corrupted
        state.nCorrupted = state.nCorrupted + 1;
        state.lastCorrupted = state.nChecked;
        logLine = corruptedLine(state.nChecked, report);
        count = state.nCorrupted;
    elseif report.delayed && ~ignoreDelay && ~withinClockDrift(report)
        beforeS = 0;
        if report.hasPreviousEnsemble
            beforeS = max(report.gapErrorSeconds, 0);
        end
        insideS = max(report.spanErrorSeconds, 0);
        state.nDelayed = state.nDelayed + 1;
        state.lostTimeS = state.lostTimeS + beforeS + insideS;
        logLine = sprintf( ...
            ['Ensemble #%d: acquisition delayed by %.2f ms (%.2f ms before it, ' ...
             '%.2f ms inside it).'], ...
            state.nChecked, 1e3 * (beforeS + insideS), 1e3 * beforeS, 1e3 * insideS ...
        );
        count = state.nDelayed;
    else
        return
    end

    if count > LOG_FIRST && mod(count, LOG_EVERY) ~= 0
        logLine = '';
    elseif count == LOG_FIRST
        logLine = [logLine sprintf(' Further events are counted and logged every %dth.', LOG_EVERY)];
    end
end


function line = corruptedLine(ensemble, report)
% Describe what is wrong with a corrupted ensemble.
    if report.nChannelDisagreements > 0
        line = sprintf( ...
            ['Ensemble #%d: RF time tags disagree between channels in %d of %d ' ...
             'events (first at event %d, up to %d ticks apart).'], ...
            ensemble, report.nChannelDisagreements, report.nEventsChecked, ...
            report.firstDisagreeingEvent + 1, report.maxChannelSpreadTicks ...
        );
    elseif report.minStepTicks < 0
        line = sprintf( ...
            'Ensemble #%d: RF time tags step backwards by %d ticks at event %d.', ...
            ensemble, -report.minStepTicks, report.minStepEvent + 1 ...
        );
    elseif report.hasPreviousEnsemble && report.gapErrorSeconds < 0
        line = sprintf( ...
            'Ensemble #%d: starts %.3f ms before the previous ensemble ended.', ...
            ensemble, -1e3 * report.gapErrorSeconds ...
        );
    else
        line = sprintf( ...
            'Ensemble #%d: RF time tags span %.3f ms less than the events need.', ...
            ensemble, -1e3 * report.spanErrorSeconds ...
        );
    end
end


function tf = withinClockDrift(report)
% True when the delay is no more than the drift between the Vantage's clocks.
%
% The sequencer and the tag counter run on different clocks. On one Vantage the span
% of a 603 ms ensemble came out 0.09 ms long, about 150 ppm, which crossed EchoFrame's
% 3-tick tolerance every few ensembles. 500 ppm of the span covers that with room.
    DRIFT = 5e-4;
    allowance = DRIFT * max(report.spanSeconds, 0);
    beforeS = 0;
    if report.hasPreviousEnsemble
        beforeS = max(report.gapErrorSeconds, 0);
    end
    tf = beforeS <= allowance && max(report.spanErrorSeconds, 0) <= allowance;
end
