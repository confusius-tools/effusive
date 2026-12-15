classdef EchoDelayTest < matlab.unittest.TestCase
% Tests that the receive window starts at the echo delay of the lens and pulse.
%
% The tests that call VSX need Vantage on the path, for example through
% `effusive.vantage.activateVantage`, and are skipped otherwise. Run from the
% repository root with
%
%     matlab -batch "addpath(pwd); addpath('tests/matlab'); runtests('EchoDelayTest')"

    methods (Test)
        function receiveWindowStartsAtTheEchoDelay(testCase)
            ReceiveSpec = effusive.sequences.configureReceiveSpec( ...
                128, 128, 15.625, 8.45, 1510, 'BS100BW', 100, 0, 12, 3, 100, 84, 1, ...
                nan(1, 8), 2);
            Receive = effusive.sequences.configureReceive(15.625, ReceiveSpec);
            testCase.verifyEqual(Receive(1).startDepth, 8.45, 'AbsTol', 1e-12);
            testCase.verifyEqual(Receive(1).endDepth - Receive(1).startDepth, ...
                ReceiveSpec.endDepthWavelengths, 'AbsTol', 1e-12);
        end

        function aWholeNumberOfBlocksDoesNotRoundUp(testCase)
            % Two blocks of 128 samples at 15.625 MHz, BS100BW and 1510 m/s.
            depthMm = 256 / (15.625e6 / 1510 * 2) * 1e3 / 2;
            ReceiveSpec = effusive.sequences.configureReceiveSpec( ...
                128, 128, 15.625, 0, 1510, 'BS100BW', 100, 0, depthMm, 3, 100, 84, 1, ...
                nan(1, 8), 2);
            testCase.verifyEqual(ReceiveSpec.nSamples, 256);
        end

        function givenSamplesSetTheDepth(testCase)
            % Replay records the samples of its RF, whatever the depth asked.
            ReceiveSpec = effusive.sequences.configureReceiveSpec( ...
                128, 128, 15.625, 0, 1510, 'BS100BW', 100, 0, 12, 3, 100, 84, 1, ...
                nan(1, 8), 2, 384);
            testCase.verifyEqual(ReceiveSpec.nSamples, 384);
            testCase.verifyEqual(ReceiveSpec.actualEndDepthMm, ...
                384 / (15.625e6 / 1510 * 2) * 1e3 / 2, 'AbsTol', 1e-12);
            testCase.verifyError(@() effusive.sequences.configureReceiveSpec( ...
                128, 128, 15.625, 0, 1510, 'BS100BW', 100, 0, 12, 3, 100, 84, 1, ...
                nan(1, 8), 2, 200), 'effusive:receiveSpec:nSamples');
        end

        function echoDelayIsTheLensPlusHalfThePulsePeak(testCase)
            testCase.assumeEqual(exist('computeTWWaveform', 'file'), 2, ...
                'Vantage is not on the path.');
            Trans = computeTrans(struct('name', 'L22-14v', 'units', 'mm'));
            TW = effusive.sequences.configureTransmitWaveform(Trans.frequency * 1e6, 3);
            delay = effusive.sequences.computeEchoDelay(Trans, TW, 1510);
            [~, peak] = testCase.peakAsVsxGivesIt(Trans, TW);
            wavelengthMm = 1510 / (Trans.frequency * 1e3);
            testCase.verifyEqual(delay, Trans.lensCorrection / wavelengthMm + peak / 2, ...
                'AbsTol', 1e-12);
        end

        function baseWorkspaceIsLeftAsItWas(testCase)
            testCase.assumeEqual(exist('computeTWWaveform', 'file'), 2, ...
                'Vantage is not on the path.');
            evalin('base', 'clear(''Trans'')');
            assignin('base', 'Resource', struct('marker', 1));
            assignin('base', 'TPC', struct('maxHighVoltage', 7));
            testCase.addTeardown(@() evalin('base', 'clear(''Resource'', ''TPC'')'));
            Trans = computeTrans(struct('name', 'L22-14v', 'units', 'mm'));
            effusive.sequences.computeEchoDelay( ...
                Trans, effusive.sequences.configureTransmitWaveform(15.625e6, 3), 1510);
            testCase.verifyEqual(evalin('base', 'exist(''Trans'', ''var'')'), 0);
            testCase.verifyEqual(evalin('base', 'Resource'), struct('marker', 1));
            testCase.verifyEqual(evalin('base', 'TPC'), struct('maxHighVoltage', 7));
        end
    end

    methods (Access = private)
        function [wvfm, peak] = peakAsVsxGivesIt(~, Trans, TW)
            assignin('base', 'Trans', Trans);
            assignin('base', 'Resource', struct('Parameters', struct('verbose', 0)));
            cleanup = onCleanup(@() evalin('base', 'clear(''Trans'', ''Resource'')')); %#ok<NASGU>
            [wvfm, peak] = computeTWWaveform(TW);
        end
    end
end
